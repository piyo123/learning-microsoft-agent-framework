import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent_framework import Agent, WorkflowBuilder, WorkflowContext, executor, tool
from agent_framework.anthropic import ClaudeAgent
from agent_framework.observability import create_resource, enable_instrumentation
from agent_framework.openai import OpenAIChatClient


class PurchaseCheck(BaseModel):
    product_id: str
    quantity: int = Field(gt=0)
    unit_price: int | None = None
    total: int | None = None


calls = []


def record_tool(name, arguments, value):
    # 実際の Tool 実行と、その時点の Trace Context を記録する。
    context = trace.get_current_span().get_span_context()
    calls.append((name, arguments, value))
    print(f"[TOOL] {name}{arguments} = {value}")
    print("  Active Trace:", f"{context.trace_id:032x}" if context.is_valid else "None")
    print("  Active Span: ", f"{context.span_id:016x}" if context.is_valid else "None")
    return value


@tool(approval_mode="never_require")
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product ID."""
    return record_tool("get_price", (product_id,), {"A001": 150000}[product_id])


@tool(approval_mode="never_require")
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    return record_tool("calculate_total", (unit_price, quantity), unit_price * quantity)


async def run_stage(agent, prompt, tool_name, arguments):

    # Agent の種類によらず同じ run() インターフェースを利用する。
    session = agent.create_session()

    print(f"\n[AGENT] {agent.name} ({type(agent).__name__})")
    print("Session ID:", session.session_id)
    
    before = len(calls)
    response = await agent.run(prompt, session=session)
    
    print("Response:", response.text)
    print("Service Session ID:", session.service_session_id)

    # 回答の文章ではなく、実際の Tool 結果を次の Executor へ渡す。
    actual = calls[before:]
    if response.user_input_requests or len(actual) != 1 or actual[0][:2] != (tool_name, arguments):
        raise RuntimeError(f"Unexpected tool calls: {actual}")
    
    return actual[0][2]


def build_workflow(price_agent, total_agent):

    @executor(id="get_unit_price")
    async def get_unit_price(data: PurchaseCheck, ctx: WorkflowContext[PurchaseCheck]) -> None:
        price = await run_stage(
            price_agent, f"商品{data.product_id}の単価をget_priceで取得してください。",
            "get_price", (data.product_id,),
        )

        # Session ではなく構造化された業務データを引き継ぐ。
        next_data = data.model_copy(update={"unit_price": price})
        print("[HANDOFF]", next_data.model_dump_json())
        await ctx.send_message(next_data)

    @executor(id="get_total")
    async def get_total(data: PurchaseCheck, ctx: WorkflowContext[Never, PurchaseCheck]) -> None:
        total = await run_stage(
            total_agent, f"単価{data.unit_price}円、数量{data.quantity}台の合計を"
            "calculate_totalで計算してください。",
            "calculate_total", (data.unit_price, data.quantity),
        )
        await ctx.yield_output(data.model_copy(update={"total": total}))

    return (
        WorkflowBuilder(name="PurchaseWorkflow", start_executor=get_unit_price, output_from=[get_total])
        .add_edge(get_unit_price, get_total)
        .build()
    )


def show_spans(exporter, app_trace_id):
    
    print("\n=== Trace Summary ===")
    spans = sorted(exporter.get_finished_spans(), key=lambda s: s.start_time)

    for span in spans:
        
        attrs = span.attributes or {}
        parent = f"{span.parent.span_id:016x}" if span.parent else "None"
        elapsed = (span.end_time - span.start_time) / 1e9

        print(f"[SPAN] {span.name} | {elapsed:.3f}s")
        print(f"  Trace: {span.context.trace_id:032x} | Same as Application: "
              f"{span.context.trace_id == app_trace_id}")
        print(f"  Span:  {span.context.span_id:016x} | Parent: {parent}")
        
        if attrs.get("gen_ai.operation.name") == "invoke_agent":
            # Agent Span と Chat Span で Token 数を二重計上しない。
            print(f"  Provider: {attrs.get('gen_ai.provider.name', '-')}"
                  f" | Input tokens: {attrs.get('gen_ai.usage.input_tokens', '-')}"
                  f" | Output tokens: {attrs.get('gen_ai.usage.output_tokens', '-')}")

    for operation in ("invoke_agent", "chat", "execute_tool"):
        count = sum((s.attributes or {}).get("gen_ai.operation.name") == operation for s in spans)
        print(f"{operation} spans: {count}")


async def main():
    # MAF の Telemetry をメモリに収集する。Claude Runtime 独自の Exporter は設定しない。
    exporter = InMemorySpanExporter()
    provider = TracerProvider(resource=create_resource(service_name="maf-learning"))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    enable_instrumentation(enable_sensitive_data=False)

    try:
        with TemporaryDirectory(prefix="maf-claude-") as temp:
            work, config = Path(temp) / "work", Path(temp) / "config"
            work.mkdir()
            config.mkdir()
            async with (
                AsyncOpenAI(
                    api_key=os.environ["AZURE_OPENAI_API_KEY"],
                    base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
                ) as openai_client,

                ClaudeAgent(
                    name="TotalAgent",
                    instructions="Call calculate_total exactly once with the given values. Answer in Japanese.",
                    tools=[calculate_total],
                    default_options={
                        "model": "claude-sonnet-5",
                        "cwd": str(work),
                        "env": {"CLAUDE_CONFIG_DIR": str(config)},
                        "tools": [],
                        "setting_sources": [],
                        "strict_mcp_config": True,
                        "permission_mode": "default",
                        "max_turns": 6,
                    },
                ) as total_agent,
            ):
                
                price_agent = Agent(
                    client=OpenAIChatClient(model="gpt-6.1-sol", async_client=openai_client),
                    name="PriceAgent",
                    instructions="Call get_price exactly once. Report its result in Japanese.",
                    tools=[get_price],
                    default_options={"store": False},
                )

                workflow = build_workflow(price_agent, total_agent)

                # build 時の独立 Trace を除外し、Workflow 実行時だけ比較する。
                exporter.clear()
                tracer = trace.get_tracer("maf-learning.application")

                with tracer.start_as_current_span("app.purchase_check") as span:
                    app_trace_id = span.get_span_context().trace_id
                    result = await workflow.run(PurchaseCheck(product_id="A001", quantity=10))

                outputs = result.get_outputs()

                print("\n=== Workflow Output ===")

                for output in outputs:
                    print(output.model_dump_json(indent=2))
                
                print("Tool Calls:", [call[0] for call in calls])
                
                passed = (
                    len(outputs) == 1
                    and outputs[0].unit_price == 150000
                    and outputs[0].total == 1500000
                    and calls == [("get_price", ("A001",), 150000),
                                    ("calculate_total", (150000, 10), 1500000)]
                )
                
                print("[BUSINESS CHECK]", "PASS" if passed else "FAIL")
                show_spans(exporter, app_trace_id)
    finally:
        provider.shutdown()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
