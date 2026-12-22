import asyncio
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


# --------------------------------------------------
# 2. Executor: Validate Product ID
# --------------------------------------------------

@executor(id="validate_product")
async def validate_product(
    product_id: str,
    ctx: WorkflowContext[str],
) -> None:

    print(f"[VALIDATE] Product ID: {product_id}")

    # 入力データを検証する。
    if not product_id:
        raise ValueError("Product ID is required")

    # 次の Executor へデータを渡す。
    await ctx.send_message(product_id)


# --------------------------------------------------
# 3. Executor: Get Stock
# --------------------------------------------------

@executor(id="get_stock")
async def get_stock(
    product_id: str,
    ctx: WorkflowContext[dict],
) -> None:

    print(f"[GET STOCK] Product ID: {product_id}")

    product = STOCK.get(product_id)

    if product is None:
        result = {
            "found": False,
            "product_id": product_id,
        }

    else:
        result = {
            "found": True,
            "product_id": product_id,
            **product,
        }

    # 次の Executor へ Dictionary を渡す。
    await ctx.send_message(result)


# --------------------------------------------------
# 4. Executor: Format Result
# --------------------------------------------------

@executor(id="format_result")
async def format_result(
    stock: dict,
    ctx: WorkflowContext[Never, str],
) -> None:

    print("[FORMAT] Formatting stock information")

    if not stock["found"]:
        message = (
            f"商品{stock['product_id']}は存在しません。"
        )

    else:
        message = (
            f"商品{stock['product_id']}"
            f"（{stock['name']}）の在庫数は"
            f"{stock['quantity']}台です。"
        )

    # Workflow 全体の最終出力として返す。
    await ctx.yield_output(message)


# --------------------------------------------------
# 5. Build Workflow
# --------------------------------------------------

def create_workflow():

    workflow = (
        WorkflowBuilder(
            start_executor=validate_product
        )
        .add_edge(
            validate_product,
            get_stock,
        )
        .add_edge(
            get_stock,
            format_result,
        )
        .build()
    )

    return workflow


# --------------------------------------------------
# 6. Run Workflow
# --------------------------------------------------

async def run_test(product_id: str):

    print("\n" + "=" * 60)
    print(f"Input: {product_id}")

    # テストごとに独立した Workflow を作成する。
    workflow = create_workflow()

    result = await workflow.run(product_id)

    print("\n=== Workflow Output ===")

    for output in result.get_outputs():
        print(output)


# --------------------------------------------------
# 7. Main
# --------------------------------------------------

async def main():

    # Case 1: 存在する商品
    await run_test("A001")

    # Case 2: 存在しない商品
    await run_test("X999")


if __name__ == "__main__":
    asyncio.run(main())