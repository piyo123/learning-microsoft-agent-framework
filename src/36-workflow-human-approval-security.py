import asyncio

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Never

from agent_framework import (
    Executor,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    response_handler,
)


# --------------------------------------------------
# 1. Product Data
# --------------------------------------------------

PRICES = {
    "A001": 150000,
}


# --------------------------------------------------
# 2. User and Permission Data
# --------------------------------------------------

USERS = {
    "alice": "Manager",
    "bob": "Employee",
    "charlie": "Administrator",
}

ROLE_PERMISSIONS = {
    "Manager": {"approve_price_change"},
    "Employee": set(),
    "Administrator": {"approve_price_change"},
}


# --------------------------------------------------
# 3. Request and Response Models
# --------------------------------------------------

@dataclass
class PriceChangeRequest:
    product_id: str
    old_price: int
    new_price: int


@dataclass
class ApprovalResponse:
    user_id: str
    approved: bool


# --------------------------------------------------
# 4. Authorization
# --------------------------------------------------

def is_authorized(
    user_id: str,
    permission: str,
) -> bool:

    role = USERS.get(user_id)

    if role is None:
        return False

    permissions = ROLE_PERMISSIONS.get(
        role,
        set(),
    )

    return permission in permissions


# --------------------------------------------------
# 5. Audit Log
# --------------------------------------------------

def write_audit_log(
    user_id: str,
    action: str,
    product_id: str,
    result: str,
) -> None:

    timestamp = datetime.now(
        timezone.utc
    ).isoformat()

    print(
        f"[AUDIT] "
        f"timestamp={timestamp} "
        f"user={user_id} "
        f"action={action} "
        f"product={product_id} "
        f"result={result}"
    )


# --------------------------------------------------
# 6. Review Executor
# --------------------------------------------------

class ReviewExecutor(Executor):

    def __init__(self):

        super().__init__(id="review")

    # ----------------------------------------------
    # Request Human Approval
    # ----------------------------------------------

    @handler
    async def handle_price_change(
        self,
        request: PriceChangeRequest,
        ctx: WorkflowContext[Never, str],
    ) -> None:

        print("[REVIEW] Price change requested")

        await ctx.request_info(
            request_data=request,
            response_type=ApprovalResponse,
        )

        print("[REVIEW] Approval request sent")

    # ----------------------------------------------
    # Handle Human Response
    # ----------------------------------------------

    @response_handler
    async def handle_approval(
        self,
        original_request: PriceChangeRequest,
        response: ApprovalResponse,
        ctx: WorkflowContext[Never, str],
    ) -> None:

        user_id = response.user_id
        product_id = original_request.product_id

        print(f"\n[REVIEW] User: {user_id}")
        print(f"[REVIEW] Role: {USERS.get(user_id)}")
        print(f"[REVIEW] Approval: {response.approved}")

        # ------------------------------------------
        # Authorization Check
        # ------------------------------------------

        if not is_authorized(
            user_id,
            "approve_price_change",
        ):

            print("[SECURITY] Access denied")

            write_audit_log(
                user_id=user_id,
                action="approve_price_change",
                product_id=product_id,
                result="ACCESS_DENIED",
            )

            await ctx.yield_output(
                "価格変更を承認する権限がありません。"
            )

            return

        print("[SECURITY] Authorization successful")

        # ------------------------------------------
        # Rejected
        # ------------------------------------------

        if not response.approved:

            write_audit_log(
                user_id=user_id,
                action="approve_price_change",
                product_id=product_id,
                result="REJECTED",
            )

            await ctx.yield_output(
                f"商品{product_id}の"
                "価格変更は却下されました。"
            )

            return

        # ------------------------------------------
        # Approved
        # ------------------------------------------

        PRICES[product_id] = (
            original_request.new_price
        )

        write_audit_log(
            user_id=user_id,
            action="approve_price_change",
            product_id=product_id,
            result="APPROVED",
        )

        await ctx.yield_output(
            f"商品{product_id}の価格を"
            f"{original_request.old_price:,}円から"
            f"{original_request.new_price:,}円に"
            "変更しました。"
        )


# --------------------------------------------------
# 7. Create Workflow
# --------------------------------------------------

def create_workflow():

    review = ReviewExecutor()

    return (
        WorkflowBuilder(
            name="SecurePriceChangeWorkflow",
            start_executor=review,
        )
        .build()
    )


# --------------------------------------------------
# 8. Process Events
# --------------------------------------------------

async def process_events(stream):

    pending_requests = []

    async for event in stream:

        if event.type == "request_info":

            print("\n[HITL] Human approval requested")

            pending_requests.append(event)

        elif event.type == "output":

            print("\n=== Workflow Output ===")
            print(event.data)

    return pending_requests


# --------------------------------------------------
# 9. Main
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

    stream = workflow.run(
        request,
        stream=True,
    )

    pending_requests = await process_events(stream)

    responses = {}

    for event in pending_requests:

        request = event.data

        print("\n=== Human Approval ===")
        print(f"Request ID: {event.request_id}")
        print(f"商品ID: {request.product_id}")
        print(f"現在価格: {request.old_price:,}円")
        print(f"変更後価格: {request.new_price:,}円")

        # ------------------------------------------
        # Simulated Authenticated User
        # ------------------------------------------

        print("\n=== Available Users ===")

        for user_id, role in USERS.items():
            print(f"{user_id}: {role}")

        user_id = input(
            "\nUser ID: "
        ).strip().lower()

        answer = input(
            "価格変更を承認しますか？ (y/n): "
        ).strip().lower()

        while answer not in ("y", "n"):

            answer = input(
                "y または n を入力してください: "
            ).strip().lower()

        # ------------------------------------------
        # Structured Approval Response
        # ------------------------------------------

        responses[event.request_id] = ApprovalResponse(
            user_id=user_id,
            approved=(answer == "y"),
        )

    if responses:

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