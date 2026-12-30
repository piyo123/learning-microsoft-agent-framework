import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Never

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from agent_framework import (
    Agent, WorkflowBuilder, WorkflowContext, create_harness_agent, executor, tool,
)
from agent_framework.github import GitHubCopilotAgent, GitHubCopilotOptions
from agent_framework.openai import OpenAIChatClient
from copilot import CopilotClient
from copilot.generated.rpc import PermissionDecisionApproveOnce, PermissionDecisionUserNotAvailable
from copilot.session_events import PermissionRequestCustomTool


MODEL = "gpt-6.1-sol"

# デモは逐次実行。実際の Tool 呼び出しを記録する。
calls = []
sessions = []


class PurchaseCheck(BaseModel):
    # Agent 間の会話履歴ではなく、Workflow が引き継ぐ業務データ。
    product_id: str
    quantity: int = Field(gt=0)
    stock: int | None = None
    unit_price: int | None = None
    total: int | None = None
    status: str = "RECEIVED"
    report: str = ""


def record(name, arguments, value):
    calls.append((name, arguments, value))
    print(f"[TOOL] {name}{arguments} = {value}")
    return value


@tool(approval_mode="never_require")
def get_stock(product_id: str) -> int:
    """Get product stock quantity."""
    return record("get_stock", (product_id,), {"A001": 12}[product_id])


@tool(approval_mode="never_require")
def get_price(product_id: str) -> int:
    """Get product unit price in JPY."""
    return record("get_price", (product_id,), {"A001": 150000}[product_id])


@tool(approval_mode="never_require")
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate total price in JPY."""
    return record("calculate_total", (unit_price, quantity), unit_price * quantity)


def approve_calculation(request, context):
    # 副作用のない計算 Tool のみを許可する。
    if isinstance(request, PermissionRequestCustomTool) and request.tool_name == "calculate_total":
        return PermissionDecisionApproveOnce()
    return PermissionDecisionUserNotAvailable()


async def run_stage(agent, prompt, expected_tool, expected_args):

    # 3種類の Agent が共通のインターフェースを利用できる。
    session = agent.create_session()
    sessions.append(session.session_id)
    print(f"[AGENT] {agent.name} ({type(agent).__name__})")
    print("Session ID:", session.session_id)

    before = len(calls)
    response = await agent.run(prompt, session=session)
    print("[RESPONSE]", response.text)
    if session.service_session_id:
        print("Service Session ID:", session.service_session_id)

    # LLM の文章から数値を推測せず、実際の Tool 実行記録を検証する。
    actual = calls[before:]
    if (
        response.user_input_requests
        or len(actual) != 1
        or actual[0][:2] != (expected_tool, expected_args)
    ):
        raise RuntimeError(f"Unexpected stage result: {expected_tool}, calls={actual}")

    return actual[0][2], response.text


def build_workflow(stock_agent, price_agent, report_agent):
    @executor(id="check_stock")
    async def check_stock(
        data: PurchaseCheck, ctx: WorkflowContext[PurchaseCheck, PurchaseCheck]
    ) -> None:
        
        print("\n[EXECUTOR] check_stock")

        data.stock, _ = await run_stage(
            stock_agent, f"商品{data.product_id}の在庫数をget_stockで確認してください。",
            "get_stock", (data.product_id,),
        )

        # 在庫不足の判断は LLM ではなく Workflow 側で行う。
        if data.stock < data.quantity:
            data.status = "INSUFFICIENT_STOCK"
            await ctx.yield_output(data)
        else:
            await ctx.send_message(data)

    @executor(id="get_unit_price")
    async def get_unit_price(
        data: PurchaseCheck, ctx: WorkflowContext[PurchaseCheck]
    ) -> None:
        
        print("\n[EXECUTOR] get_unit_price")

        data.unit_price, _ = await run_stage(
            price_agent, f"商品{data.product_id}の単価をget_priceで確認してください。",
            "get_price", (data.product_id,),
        )

        print("[HANDOFF]", data.model_dump_json())
        
        await ctx.send_message(data)

    @executor(id="create_report")
    async def create_report(
        data: PurchaseCheck, ctx: WorkflowContext[Never, PurchaseCheck]
    ) -> None:
        
        print("\n[EXECUTOR] create_report")
        
        # 別の Agent の Session を渡さず、必要な業務データだけを入力する。
        data.total, data.report = await run_stage(
            report_agent,
            "以下の商品情報から購入確認レポートを作成してください。\n" + data.model_dump_json(exclude={"status", "report", "total"}),
            "calculate_total", (data.unit_price, data.quantity),
        )

        data.status = "READY"
        await ctx.yield_output(data)

    # Workflow の遷移と終了条件は、Harness 内部のループから独立している。
    return (
        WorkflowBuilder(
            name="PurchaseWorkflow",
            start_executor=check_stock,
            output_from=[check_stock, create_report],
        )
        .add_edge(check_stock, get_unit_price)
        .add_edge(get_unit_price, create_report)
        .build()
    )


async def main():
    with TemporaryDirectory(prefix="maf-workflow-") as temp:
        root = Path(temp)
        work = root / "work"
        home = root / "copilot-data"
        work.mkdir()
        home.mkdir()

        async with (
            AsyncOpenAI(
                api_key=os.environ["AZURE_OPENAI_API_KEY"],
                base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
            ) as openai_client,

            CopilotClient(
                mode="empty",
                base_directory=str(home),
                working_directory=str(work),
                use_logged_in_user=False,
            ) as copilot_client,
        ):
            client = OpenAIChatClient(model=MODEL, async_client=openai_client)

            # Basic Agent
            stock_agent = Agent(
                client=client,
                name="StockAgent",
                instructions="Call get_stock exactly once. Report its result in Japanese.",
                tools=[get_stock],
                default_options={"store": False},
            )

            # MAF Harness Agent
            price_agent = create_harness_agent(
                client=client,
                name="PriceAgent",
                agent_instructions="Call get_price exactly once. Report its result in Japanese.",
                tools=[get_price],
                disable_todo=True,
                disable_mode=True,
                disable_file_memory=True,
                disable_web_search=True,
                default_options={"store": False},
            )

            # Copilot Harness Agent
            async with GitHubCopilotAgent(
                client=copilot_client,
                name="ReportAgent",
                instructions="""
                    Use the given product_id, quantity, stock and unit_price.
                    Call calculate_total exactly once with unit_price and quantity.
                    Report the verified information and total in Japanese.
                    Do not place orders or reserve stock.
                    Do not include workflow status in the report.
                """,
                tools=[calculate_total],
                default_options=GitHubCopilotOptions(
                    model=MODEL,
                    provider={
                        "type": "openai",
                        "wire_api": "responses",
                        "base_url": os.environ["AZURE_OPENAI_ENDPOINT"],
                        "api_key": os.environ["AZURE_OPENAI_API_KEY"],
                    },
                    available_tools=["custom:calculate_total"],
                    enable_config_discovery=False,
                    working_directory=str(work),
                    on_permission_request=approve_calculation,
                    timeout=120,
                ),
            ) as report_agent:
                
                workflow = build_workflow(stock_agent, price_agent, report_agent)

                for quantity in (10, 20):
                    print(f"\n=== Purchase quantity: {quantity} ===")
                    calls.clear()
                    sessions.clear()
                    result = await workflow.run(PurchaseCheck(product_id="A001", quantity=quantity))
                    outputs = result.get_outputs()
                    if len(outputs) != 1 or not isinstance(outputs[0], PurchaseCheck):
                        print("[CHECK] Unexpected workflow outputs:", outputs)
                        continue

                    data = outputs[0]
                    names = [call[0] for call in calls]
                    print("\n=== Workflow Output ===")
                    print(data.model_dump_json(indent=2))
                    print("Tool Calls:", names)
                    print("Distinct Sessions:", len(set(sessions)) == len(sessions))

                    if quantity == 10:
                        passed = (
                            data.status == "READY" and data.stock == 12
                            and data.unit_price == 150000 and data.total == 1500000
                            and names == ["get_stock", "get_price", "calculate_total"]
                            and "1500000" in data.report.replace(",", "")
                            and len(set(sessions)) == 3
                        )
                    else:
                        passed = (
                            data.status == "INSUFFICIENT_STOCK" and data.stock == 12
                            and data.unit_price is None and data.total is None
                            and names == ["get_stock"] and len(sessions) == 1
                        )
                    print("[CHECK]", "PASS" if passed else "FAIL")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
