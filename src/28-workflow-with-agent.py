import asyncio
import json
import os
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    WorkflowBuilder,
    WorkflowContext,
    executor,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Mock Database
# --------------------------------------------------

STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}

PRICES = {
    "A001": 150000,
    "B002": 35000,
}


# --------------------------------------------------
# 2. Executor: Dispatch
# --------------------------------------------------

@executor(id="dispatch")
async def dispatch(
    product_id: str,
    ctx: WorkflowContext[str],
) -> None:

    print(f"[DISPATCH] Product ID: {product_id}")

    await ctx.send_message(product_id)


# --------------------------------------------------
# 3. Executor: Get Stock
# --------------------------------------------------

@executor(id="get_stock")
async def get_stock(
    product_id: str,
    ctx: WorkflowContext[dict],
) -> None:

    print("[STOCK] Start")
    start = time.perf_counter()

    await asyncio.sleep(2)

    product = STOCK.get(product_id)

    result = {
        "source": "stock",
        "product_id": product_id,
        "name": product["name"] if product else None,
        "quantity": product["quantity"] if product else None,
    }

    elapsed = time.perf_counter() - start

    print(f"[STOCK] End: {elapsed:.3f} sec")

    await ctx.send_message(result)


# --------------------------------------------------
# 4. Executor: Get Price
# --------------------------------------------------

@executor(id="get_price")
async def get_price(
    product_id: str,
    ctx: WorkflowContext[dict],
) -> None:

    print("[PRICE] Start")
    start = time.perf_counter()

    await asyncio.sleep(3)

    price = PRICES.get(product_id)

    result = {
        "source": "price",
        "product_id": product_id,
        "price": price,
    }

    elapsed = time.perf_counter() - start

    print(f"[PRICE] End: {elapsed:.3f} sec")

    await ctx.send_message(result)


# --------------------------------------------------
# 5. Executor: Aggregate
# --------------------------------------------------

@executor(id="aggregate")
async def aggregate(
    results: list[dict],
    ctx: WorkflowContext[str],
) -> None:

    print("[AGGREGATE] Start")

    # 完了順序に依存せず結果を取得
    data = {
        item["source"]: item
        for item in results
    }

    print("[AGGREGATE] Data:")
    print(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2,
        )
    )

    # 辞書を JSON 文字列に変換して Agent へ渡す
    message = json.dumps(
        data,
        ensure_ascii=False,
    )

    print("[AGGREGATE] Sending data to Agent")

    await ctx.send_message(message)


# --------------------------------------------------
# 6. Agent Factory
# --------------------------------------------------

def create_report_agent() -> Agent:

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"], # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    return Agent(
        client=chat_client,
        name="StockReportAgent",
        instructions=(
            "You are an inventory report assistant. "
            "Always respond in Japanese. "
            "You will receive JSON containing stock and price information for one product. "
            "Generate a clear, concise report for the user. "
            "Include product ID, product name, stock quantity, and price. "
            "If stock or price data is missing, explain that clearly. "
            "Do not invent any values. "
            "Do not change the data."
        ),
    )


# --------------------------------------------------
# 7. Build Workflow
# --------------------------------------------------

def create_workflow():

    report_agent = create_report_agent()

    workflow = (
        WorkflowBuilder(
            start_executor=dispatch
        )

        # Fan-out
        .add_fan_out_edges(
            dispatch,
            [get_stock, get_price],
        )

        # Fan-in
        .add_fan_in_edges(
            [get_stock, get_price],
            aggregate,
        )

        # 集約したデータを Agent へ渡す
        .add_edge(
            aggregate,
            report_agent,
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 8. Run Workflow
# --------------------------------------------------

async def run_test(product_id: str):

    print("\n" + "=" * 60)
    print(f"Input: {product_id}")

    workflow = create_workflow()

    start = time.perf_counter()

    result = await workflow.run(product_id)

    elapsed = time.perf_counter() - start

    print("\n=== Workflow Output ===")

    for output in result.get_outputs():
        # Agent からの回答は AgentResponse として取得
        print(output.text)

    print(f"\nWorkflow elapsed: {elapsed:.3f} sec")


# --------------------------------------------------
# 9. Main
# --------------------------------------------------

async def main():

    await run_test("A001")
    await run_test("B002")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())