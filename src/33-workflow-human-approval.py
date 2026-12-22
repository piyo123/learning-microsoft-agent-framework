import asyncio
from dataclasses import dataclass
from typing import Never

from agent_framework import (
    Executor,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    response_handler,
)


# --------------------------------------------------
# 1. Mock Database
# --------------------------------------------------

PRICES = {
    "A001": 150000,
}


# --------------------------------------------------
# 2. Request Data
# --------------------------------------------------

@dataclass
class PriceChangeRequest:
    product_id: str
    old_price: int
    new_price: int


# --------------------------------------------------
# 3. Review Executor
# --------------------------------------------------

class ReviewExecutor(Executor):

    def __init__(self):
        super().__init__(id="review")

    # ----------------------------------------------
    # Initial Request
    # ----------------------------------------------

    @handler
    async def handle_price_change(
        self,
        request: PriceChangeRequest,

        # WorkflowContext[T_Message, T_Output]
        #  T_Message: 次の Executor へ送信するメッセージ型(ctx.send_message() を使用)
        #  T_Output: Workflow の外部へ出力するデータ型 (ctx.yield_output() を使用)
        ctx: WorkflowContext[Never, str],
    ) -> None:

        print("[REVIEW] Price change requested")

        # 人間に承認を要求する
        await ctx.request_info(
            request_data=request,
            response_type=bool,
        )

        print("[REVIEW] Approval request sent")

    # ----------------------------------------------
    # Human Response
    # ----------------------------------------------

    @response_handler
    async def handle_approval(
        self,
        original_request: PriceChangeRequest,
        approved: bool,
        ctx: WorkflowContext[Never, str],
    ) -> None:

        print(f"[REVIEW] Human approval: {approved}")

        product_id = original_request.product_id

        if not approved:

            # 却下された場合は変更しない
            message = (
                f"商品{product_id}の価格変更は"
                "却下されました。"
            )

            await ctx.yield_output(message)
            return

        # 承認された場合のみ価格を変更
        PRICES[product_id] = original_request.new_price

        message = (
            f"商品{product_id}の価格を"
            f"{original_request.old_price:,}円から"
            f"{original_request.new_price:,}円に"
            "変更しました。"
        )

        await ctx.yield_output(message)


# --------------------------------------------------
# 4. Build Workflow
# --------------------------------------------------

def create_workflow():

    review = ReviewExecutor()

    workflow = WorkflowBuilder(
        start_executor=review,
    ).build()

    return workflow


# --------------------------------------------------
# 5. Process Workflow Events
# --------------------------------------------------

async def process_events(stream):

    pending_requests = []

    async for event in stream:

        if event.type == "request_info":

            print("\n[HITL] Human approval requested")

            pending_requests.append(event)

        elif event.type == "output":

            print("\n[WORKFLOW OUTPUT]")
            print(event.data)

    return pending_requests


# --------------------------------------------------
# 6. Run Workflow
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    request = PriceChangeRequest(
        product_id="A001",
        old_price=PRICES["A001"],
        new_price=135000,
    )

    print("=== Initial Price ===")
    print(f"{PRICES['A001']:,}円")

    print("\n=== Start Workflow ===")

    # 最初のWorkflow実行
    stream = workflow.run(
        request,
        stream=True,
    )

    pending_requests = await process_events(stream)

    # 人間への入力要求がなければ終了
    if not pending_requests:
        print("No approval request received.")
        return

    # ----------------------------------------------
    # Human Approval
    # ----------------------------------------------

    responses = {}

    for event in pending_requests:

        approval_request = event.data

        print("\n=== Human Approval ===")

        print(
           f"Request Id: {event.request_id}"
        )

        print(
            f"商品ID: {approval_request.product_id}"
        )

        print(
            f"現在価格: "
            f"{approval_request.old_price:,}円"
        )

        print(
            f"変更後価格: "
            f"{approval_request.new_price:,}円"
        )

        answer = input(
            "価格変更を承認しますか？ (y/n): "
        ).strip().lower()

        approved = answer == "y"

        responses[event.request_id] = approved

    # ----------------------------------------------
    # Resume Workflow
    # ----------------------------------------------

    print("\n=== Resume Workflow ===")

    stream = workflow.run(
        responses=responses,
        stream=True,
    )

    await process_events(stream)

    print("\n=== Final Price ===")
    print(f"{PRICES['A001']:,}円")


if __name__ == "__main__":
    asyncio.run(main())