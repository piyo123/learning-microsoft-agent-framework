import asyncio
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import Never

from agent_framework import (
    Executor,
    FileCheckpointStorage,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    register_checkpoint_type,
    response_handler,
)


# --------------------------------------------------
# 1. Checkpoint Storage
# --------------------------------------------------

CHECKPOINT_DIR = (
    Path(__file__).parent
    / "checkpoints"
    / "experiment35"
)


# --------------------------------------------------
# 2. Price Change Request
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
            response_type=bool,
        )

        print("[REVIEW] Approval request sent")

    # ----------------------------------------------
    # Handle Human Response
    # ----------------------------------------------

    @response_handler
    async def handle_approval(
        self,
        original_request: PriceChangeRequest,
        approved: bool,
        ctx: WorkflowContext[Never, str],
    ) -> None:

        print(f"[REVIEW] Human approval: {approved}")

        if approved:

            result = (
                f"商品{original_request.product_id}の価格変更を承認しました。\n"
                f"{original_request.old_price:,}円"
                f" → {original_request.new_price:,}円"
            )

        else:

            result = (
                f"商品{original_request.product_id}の"
                "価格変更は却下されました。"
            )

        await ctx.yield_output(result)


# --------------------------------------------------
# 4. Create Workflow
# --------------------------------------------------

def create_workflow(storage):

    review = ReviewExecutor()

    workflow = (
        WorkflowBuilder(
            name="PriceChangeApprovalWorkflow",
            start_executor=review,
            checkpoint_storage=storage,
        )
        .build()
    )

    print(f"Workflow Name: {workflow.name}")

    return workflow


# --------------------------------------------------
# 5. Process Events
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
# 6. Start Workflow
# --------------------------------------------------

async def start_workflow(storage):

    workflow = create_workflow(storage)

    request = PriceChangeRequest(
        product_id="A001",
        old_price=150000,
        new_price=135000,
    )

    print("=== Start Workflow ===")

    stream = workflow.run(
        request,
        stream=True,
    )

    pending_requests = await process_events(stream)

    if not pending_requests:

        raise RuntimeError(
            "No human approval request received."
        )

    # Checkpoints are created automatically
    checkpoints = await storage.list_checkpoints(
        workflow_name=workflow.name
    )

    print("\n=== Saved Checkpoints ===")

    for checkpoint in checkpoints:

        print(
            f"Checkpoint ID: {checkpoint.checkpoint_id}"
        )

        print(
            f"Iteration: {checkpoint.iteration_count}"
        )

    print("\n=== Process Exit ===")

    print(
        "承認待ちの状態を保存しました。"
    )

    print(
        "Pythonプロセスを終了します。"
    )


# --------------------------------------------------
# 7. Resume Workflow
# --------------------------------------------------

async def resume_workflow(storage):

    workflow = create_workflow(storage)

    print("=== Resume Workflow ===")

    # Get the latest checkpoint
    checkpoint = await storage.get_latest(
        workflow_name=workflow.name
    )

    if checkpoint is None:

        raise RuntimeError(
            "No checkpoint found."
        )

    print(
        f"Restoring Checkpoint ID: "
        f"{checkpoint.checkpoint_id}"
    )

    print(
        f"Iteration: {checkpoint.iteration_count}"
    )

    # Restore the workflow from checkpoint
    stream = workflow.run(
        checkpoint_id=checkpoint.checkpoint_id,
        stream=True,
    )

    pending_requests = await process_events(stream)

    if not pending_requests:

        raise RuntimeError(
            "No pending approval request found "
            "after checkpoint restoration."
        )

    # ----------------------------------------------
    # Human Approval
    # ----------------------------------------------

    responses = {}

    for event in pending_requests:

        request = event.data

        print("\n=== Human Approval ===")

        print(f"Request ID: {event.request_id}")

        print(f"商品ID: {request.product_id}")

        print(
            f"現在価格: {request.old_price:,}円"
        )

        print(
            f"変更後価格: {request.new_price:,}円"
        )

        answer = input(
            "価格変更を承認しますか？ (y/n): "
        ).strip().lower()

        if answer not in ("y", "n"):

            raise ValueError(
                "Please enter y or n."
            )

        approved = answer == "y"

        responses[event.request_id] = approved

    # ----------------------------------------------
    # Continue Workflow
    # ----------------------------------------------

    print("\n=== Continue Workflow ===")

    stream = workflow.run(
        responses=responses,
        stream=True,
    )

    await process_events(stream)


# --------------------------------------------------
# 8. Main
# --------------------------------------------------

async def main():

    if len(sys.argv) != 2:

        print(
            "Usage: python "
            "35-workflow-checkpoint-resume.py "
            "[start|resume]"
        )

        return

    mode = sys.argv[1]

    # Register custom checkpoint type
    register_checkpoint_type(
        PriceChangeRequest
    )

    # Create persistent storage
    storage = FileCheckpointStorage(
        storage_path=CHECKPOINT_DIR
    )

    if mode == "start":
        await start_workflow(storage)

    elif mode == "resume":
        await resume_workflow(storage)

    else:
        raise ValueError(
            f"Unknown mode: {mode}"
        )


if __name__ == "__main__":
    asyncio.run(main())