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
# 2. Executor: Check Product
# --------------------------------------------------

@executor(id="check_product")
async def check_product(
    product_id: str,
    ctx: WorkflowContext[dict],
) -> None:

    print(f"[CHECK] Product ID: {product_id}")

    exists = product_id in STOCK

    result = {
        "product_id": product_id,
        "exists": exists,
    }

    print(f"[CHECK] Exists: {exists}")

    # 条件付きEdgeにデータを送信
    await ctx.send_message(result)


# --------------------------------------------------
# 3. Executor: Get Stock
# --------------------------------------------------

@executor(id="get_stock")
async def get_stock(
    data: dict,
    ctx: WorkflowContext[Never, str],
) -> None:

    product_id = data["product_id"]

    print(f"[GET STOCK] Product ID: {product_id}")

    product = STOCK[product_id]

    message = (
        f"商品{product_id}"
        f"（{product['name']}）の在庫数は"
        f"{product['quantity']}台です。"
    )

    await ctx.yield_output(message)


# --------------------------------------------------
# 4. Executor: Handle Unknown Product
# --------------------------------------------------

@executor(id="handle_unknown")
async def handle_unknown(
    data: dict,
    ctx: WorkflowContext[Never, str],
) -> None:

    product_id = data["product_id"]

    print(f"[UNKNOWN] Product ID: {product_id}")

    message = (
        f"商品{product_id}は存在しません。"
    )

    await ctx.yield_output(message)


# --------------------------------------------------
# 5. Build Workflow
# --------------------------------------------------

def create_workflow():

    workflow = (
        WorkflowBuilder(
            start_executor=check_product
        )

        # 商品が存在する場合
        .add_edge(
            check_product,
            get_stock,
            condition=lambda data: data["exists"],
        )

        # 商品が存在しない場合
        .add_edge(
            check_product,
            handle_unknown,
            condition=lambda data: not data["exists"],
        )

        .build()
    )

    return workflow

    # memo: condition=lambda data: data["exists"] は無名関数。下記と同意
    # def is_existing_product(data: dict) -> bool:
    #   return data["exists"]
    #
    # .add_edge(
    #   check_product,
    #   get_stock,
    #   condition=is_existing_product,
    # )


# --------------------------------------------------
# 6. Run Workflow
# --------------------------------------------------

async def run_test(product_id: str):

    print("\n" + "=" * 60)
    print(f"Input: {product_id}")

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

    # Case 3: 別の存在する商品
    await run_test("B002")


if __name__ == "__main__":
    asyncio.run(main())