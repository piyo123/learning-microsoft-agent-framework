import asyncio
import time
from typing import Never

from agent_framework import (
    WorkflowBuilder,
    WorkflowContext,
    executor,
)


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

    # 同じ商品IDを Fan-out 先へ送信する。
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

    # 外部 API への非同期通信を模擬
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

    # 外部 API への非同期通信を模擬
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
    ctx: WorkflowContext[Never, str],
) -> None:

    print("[AGGREGATE] Start")

    print("[DEBUG] Raw Fan-in results:")
    print(results)
    print("[DEBUG] ------------------")

    # Fan-in で受け取った結果を source ごとに整理する。
    # 完了順序に依存しないようにする。
    data = {
        item["source"]: item
        for item in results
    }

    print("[DEBUG] Categorized data")
    print(data)
    print("[DEBUG]------------------")

    stock = data["stock"]
    price = data["price"]

    product_id = stock["product_id"]

    if stock["quantity"] is None:
        message = f"商品{product_id}は存在しません。"

    elif price["price"] is None:
        message = (
            f"商品{product_id}の価格情報がありません。"
        )

    else:
        message = (
            f"商品{product_id}"
            f"（{stock['name']}）は、"
            f"在庫{stock['quantity']}台、"
            f"価格{price['price']:,}円です。"
        )

    print("[AGGREGATE] Completed")

    # Workflow全体の最終出力
    await ctx.yield_output(message)


# --------------------------------------------------
# 6. Build Workflow
# --------------------------------------------------

def create_workflow():

    workflow = (
        WorkflowBuilder(
            start_executor=dispatch
        )

        # Fan-out: 2つのExecutorに同じ商品IDを送る
        .add_fan_out_edges(
            dispatch,
            [get_stock, get_price],
        )

        # Fan-in: 2つの結果がそろってから集約する
        .add_fan_in_edges(
            [get_stock, get_price],
            aggregate,
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 7. Run Workflow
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
        print(output)

    print(f"\nWorkflow elapsed: {elapsed:.3f} sec")


# --------------------------------------------------
# 8. Main
# --------------------------------------------------

async def main():

    # Case 1: 存在する商品
    await run_test("A001")

    # Case 2: 別の存在する商品
    await run_test("B002")


if __name__ == "__main__":
    asyncio.run(main())