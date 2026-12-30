import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from dotenv import load_dotenv
from openai import AsyncOpenAI
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent_framework import Agent, WorkflowBuilder, WorkflowContext, create_harness_agent, executor, tool
from agent_framework.github import GitHubCopilotAgent, GitHubCopilotOptions
from agent_framework.observability import create_resource, enable_instrumentation
from agent_framework.openai import OpenAIChatClient
from copilot import CopilotClient
from copilot.generated.rpc import PermissionDecisionApproveOnce, PermissionDecisionUserNotAvailable
from copilot.session_events import PermissionRequestCustomTool


MODEL = "gpt-6.1-sol"
QUESTION = "商品A001の単価をget_priceで確認してください。"
INSTRUCTIONS = "Call get_price exactly once. Report the verified price in Japanese."
tool_calls = []


@tool(approval_mode="never_require")
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product ID."""
    price = {"A001": 150000}[product_id]
    tool_calls.append(product_id)

    # Tool が実際に動いた事実と、その時点の Trace Context を観察する。
    context = trace.get_current_span().get_span_context()
    print(f"[TOOL] get_price({product_id}) = {price}")
    print("  Active Trace:", f"{context.trace_id:032x}" if context.is_valid else "None")
    print("  Active Span: ", f"{context.span_id:016x}" if context.is_valid else "None")
    return price


def approve_demo_tool(request, context):
    if isinstance(request, PermissionRequestCustomTool) and request.tool_name == "get_price":
        return PermissionDecisionApproveOnce()
    return PermissionDecisionUserNotAvailable()


def show_spans(exporter):
    spans = sorted(exporter.get_finished_spans(), key=lambda span: span.start_time)
    print("\n=== MAF / Application Trace ===")
    for span in spans:
        attrs = span.attributes or {}
        elapsed = (span.end_time - span.start_time) / 1_000_000_000
        parent = f"{span.parent.span_id:016x}" if span.parent else "None"
        print(f"[SPAN] {span.name} | {elapsed:.3f}s | {span.status.status_code.name}")
        print(f"  Scope: {span.instrumentation_scope.name if span.instrumentation_scope else 'None'}")
        print(f"  Trace: {span.context.trace_id:032x}")
        print(f"  Span:  {span.context.span_id:016x} | Parent: {parent}")
        print(f"  Provider: {attrs.get('gen_ai.provider.name', '-')}"
              f" | Input tokens: {attrs.get('gen_ai.usage.input_tokens', '-')}"
              f" | Output tokens: {attrs.get('gen_ai.usage.output_tokens', '-')}")

    # Agent と Chat の Token 数は重複し得るため、全 Span の Token 数を合算しない。
    for operation in ("invoke_agent", "chat", "execute_tool"):
        count = sum((s.attributes or {}).get("gen_ai.operation.name") == operation for s in spans)
        print(f"{operation} spans: {count}")


async def run_case(title, agent, exporter):
    print(f"\n{'=' * 60}\n{title} ({type(agent).__name__})")
    exporter.clear()
    tool_calls.clear()

    # Workflow の構成は全 Agent で同じ。実行エンジンだけを取り替える。
    @executor(id="price_lookup")
    async def price_lookup(question: str, ctx: WorkflowContext[Never, str]) -> None:
        response = await agent.run(question, session=agent.create_session())
        await ctx.yield_output(response.text)

    workflow = WorkflowBuilder(
        name="PriceWorkflow", start_executor=price_lookup, output_from=[price_lookup]
    ).build()

    # Application のSpan の下に Workflow と Agent の Span がどう接続されるか確認する。
    tracer = trace.get_tracer("maf-learning.application")
    with tracer.start_as_current_span("app.price_lookup"):
        result = await workflow.run(QUESTION)

    outputs = result.get_outputs()
    print("\n[ANSWER]", outputs)
    print("Actual Tool Calls:", tool_calls)
    show_spans(exporter)
    passed = tool_calls == ["A001"] and any("150000" in str(o).replace(",", "") for o in outputs)
    print("[BUSINESS CHECK]", "PASS" if passed else "FAIL")


async def main():
    # MAF が生成する Span を外部サービスへ送らず、メモリ内で収集する。
    exporter = InMemorySpanExporter()
    provider = TracerProvider(resource=create_resource(service_name="maf-learning"))
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    enable_instrumentation(enable_sensitive_data=False)

    try:
        async with AsyncOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        ) as openai_client:
            
            client = OpenAIChatClient(model=MODEL, async_client=openai_client)
            basic = Agent(
                name="BasicPriceAgent", client=client, instructions=INSTRUCTIONS,
                tools=[get_price], default_options={"store": False},
            )

            # 比較に無関係な Harness の追加 Tool を無効化する。
            harness = create_harness_agent(
                name="HarnessPriceAgent", client=client, agent_instructions=INSTRUCTIONS,
                tools=[get_price], disable_todo=True, disable_mode=True,
                disable_file_memory=True, disable_web_search=True,
                default_options={"store": False},
            )

            await run_case("1: Basic Agent", basic, exporter)
            await run_case("2: MAF Harness", harness, exporter)

        with TemporaryDirectory(prefix="maf-copilot-") as temp:
            work = Path(temp) / "work"
            home = Path(temp) / "copilot-data"
            work.mkdir()
            home.mkdir()

            # Copilot Runtime 独自の Telemetry Exporter は今回は構成しない。
            async with CopilotClient(
                mode="empty", base_directory=str(home), working_directory=str(work),
                use_logged_in_user=False,
            ) as copilot_client:
                
                async with GitHubCopilotAgent(
                    name="CopilotPriceAgent", client=copilot_client,
                    instructions=INSTRUCTIONS, tools=[get_price],
                    default_options=GitHubCopilotOptions(
                        model=MODEL,
                        provider={
                            "type": "openai", "wire_api": "responses",
                            "base_url": os.environ["AZURE_OPENAI_ENDPOINT"],
                            "api_key": os.environ["AZURE_OPENAI_API_KEY"],
                        },
                        available_tools=["custom:get_price"],
                        enable_config_discovery=False, working_directory=str(work),
                        on_permission_request=approve_demo_tool, timeout=120,
                    ),
                ) as copilot_agent:
                    await run_case("3: Copilot Harness", copilot_agent, exporter)
    finally:
        provider.shutdown()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
