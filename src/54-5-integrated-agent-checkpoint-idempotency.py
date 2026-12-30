import argparse
import asyncio
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Never
from uuid import uuid4

from agent_framework import (
    Executor,
    FileCheckpointStorage,
    WorkflowBuilder,
    WorkflowContext,
    executor,
    handler,
    response_handler,
)


WORKFLOW_NAME = "ITSupportDeliveryWorkflow"


@dataclass
class Ticket:
    ticket_id: str
    requested_by: str
    answer: str
    status: str = "HUMAN_APPROVAL"


class ApprovalExecutor(Executor):
    @handler
    async def request_approval(
        self, ticket: Ticket, ctx: WorkflowContext[Ticket, Ticket]
    ) -> None:
        
        print("[HUMAN APPROVAL] Requesting approval:", ticket.ticket_id)

        # 承認要求と Ticket は Workflow の Checkpoint に保存される。
        await ctx.request_info(ticket, response_type=bool)

    @response_handler
    async def receive_approval(
        self, original_request: Ticket, response: bool,
        ctx: WorkflowContext[Ticket, Ticket]
    ) -> None:
        
        ticket = original_request

        if response is True:
            ticket.status = "APPROVED"
            await ctx.send_message(ticket)
        else:
            ticket.status = "REJECTED"
            await ctx.yield_output(ticket)


def init_send_store(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db, db:

        # Ticket ID を一意制約とし、1つの回答につき1件だけ記録する。
        db.execute("""
            CREATE TABLE IF NOT EXISTS sent_answers (
                ticket_id TEXT PRIMARY KEY,
                requested_by TEXT NOT NULL,
                answer TEXT NOT NULL
            )
        """)


def send_once(path: Path, ticket: Ticket) -> bool:

    # INSERT と重複判定を DB 側の一意制約で原子的に実行する
    # このデモでは DB への登録そのものがダミー送信である
    with closing(sqlite3.connect(path)) as db, db:
        cursor = db.execute("""
            INSERT INTO sent_answers (ticket_id, requested_by, answer)
            VALUES (?, ?, ?)
            ON CONFLICT(ticket_id) DO NOTHING
        """, (ticket.ticket_id, ticket.requested_by, ticket.answer))

        inserted = cursor.rowcount == 1

        # 同じキーに異なる送信内容が渡された場合は拒否する
        saved = db.execute("""
            SELECT requested_by, answer
            FROM sent_answers
            WHERE ticket_id = ?
        """, (ticket.ticket_id,)).fetchone()

        if saved != (ticket.requested_by, ticket.answer):
            raise ValueError("Idempotency key reused with different content.")

    return inserted


def send_count(path: Path) -> int:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(
            "SELECT COUNT(*) FROM sent_answers"
        ).fetchone()[0]


def build_workflow(
    storage: FileCheckpointStorage,
    db_path: Path
):
    approval = ApprovalExecutor(id="human_approval")
    roles = {"alice": "publisher"}

    @executor(id="send_answer")
    async def send_answer(
        ticket: Ticket,
        ctx: WorkflowContext[Never, Ticket]
    ) -> None:

        # 再開・再実行時も承認と現在の権限を確認する
        if ticket.status != "APPROVED" or not ticket.answer.strip():
            raise ValueError("An approved answer is required.")

        if roles.get(ticket.requested_by) != "publisher":
            ticket.status = "ACCESS_DENIED"
            await ctx.yield_output(ticket)
            return

        print("[AUTHZ ALLOWED]", ticket.requested_by)
        print("[SEND EXECUTOR] Ticket ID:", ticket.ticket_id)

        if send_once(db_path, ticket):
            print("[DUMMY SEND]", ticket.answer)
        else:
            print("[DUPLICATE SKIPPED] Already sent")

        # 重複の場合も、論理的な送信結果は SENT のまま
        ticket.status = "SENT"
        await ctx.yield_output(ticket)

    return (
        WorkflowBuilder(
            name=WORKFLOW_NAME,
            start_executor=approval,
            checkpoint_storage=storage,
            output_from=[approval, send_answer],
        )
        .add_edge(
            approval,
            send_answer,
            condition=lambda t: t.status == "APPROVED"
        )
        .build()
    )


async def main(mode: str, root: Path) -> None:
    manifest = root / "resume.json"
    db_path = root / "sent_answers.db"

    if mode == "start":
        # 過去の実験データを誤って上書きしない。
        root.mkdir(parents=True, exist_ok=False)
        init_send_store(db_path)

    elif not manifest.is_file() or not db_path.is_file():
        raise RuntimeError(
            "Run start first, using the same state directory."
        )

    # 1.26.0の FileCheckpointStorageはアプリ独自型の明示的な許可に対応する
    storage = FileCheckpointStorage(
        root / "checkpoints",
        allowed_checkpoint_types=[
            f"{Ticket.__module__}:{Ticket.__qualname__}"
        ],
    )

    workflow = build_workflow(storage, db_path)

    print(f"=== {mode.upper()} | PID: {os.getpid()} ===")

    if mode == "start":

        # 54-4で Judge が合格とした回答を模擬し承認待ちから開始する。
        ticket = Ticket(
            ticket_id=str(uuid4()),
            requested_by="alice",
            answer="社内パスワードは90日ごとに変更してください。",
        )

        result = await workflow.run(ticket)
        requests = result.get_request_info_events()

        checkpoint = await storage.get_latest(
            workflow_name=workflow.name
        )

        if (
            len(requests) != 1
            or result.get_outputs()
            or checkpoint is None
        ):
            raise RuntimeError(
                "Expected a pending approval checkpoint."
            )

        request_id = requests[0].request_id

        if request_id not in checkpoint.pending_request_info_events:
            raise RuntimeError("Approval request was not persisted.")

        # 再開に必要なIDを Application 側で記録する。
        manifest.write_text(
            json.dumps({
                "checkpoint_id": checkpoint.checkpoint_id,
                "request_id": request_id,
                "ticket_id": ticket.ticket_id,
            }, indent=2),
            encoding="utf-8"
        )

        print("Checkpoint ID:", checkpoint.checkpoint_id)
        print("Request ID:", request_id)
        print("Ticket ID:", ticket.ticket_id)
        print("Stored Sends:", send_count(db_path))

        print(
            "[CHECK]",
            "PASS" if send_count(db_path) == 0 else "FAIL"
        )

        print(
            "[STOP] Workflow is waiting for approval. "
            "Process can exit."
        )
        return

    # 最新Checkpointではなく承認待ち時点の Checkpoint を意図的に再利用する。
    saved = json.loads(manifest.read_text(encoding="utf-8"))

    checkpoint = await storage.load(saved["checkpoint_id"])

    if checkpoint is None:
        raise RuntimeError("Saved checkpoint not found.")

    request = checkpoint.pending_request_info_events.get(saved["request_id"])

    if (
        request is None
        or request.data.ticket_id != saved["ticket_id"]
    ):
        raise RuntimeError("Saved approval request does not match the ticket.")

    before = send_count(db_path)

    if mode == "replay" and before != 1:
        raise RuntimeError("Complete resume successfully before replay.")

    print("Restoring Checkpoint ID:", saved["checkpoint_id"])
    print("Restored Request ID:", saved["request_id"])
    print("Restored Ticket ID:", request.data.ticket_id)
    print("Draft:", request.data.answer)
    print("Stored Sends before:", before)

    # resume コマンドを学習用の承認操作とする。
    # replay では同じ Checkpoint と同じ承認結果を再送する。
    result = await workflow.run(
        checkpoint_id=saved["checkpoint_id"],
        responses={saved["request_id"]: True},
    )

    outputs = result.get_outputs()
    after = send_count(db_path)

    status = (
        outputs[0].status
        if len(outputs) == 1 and isinstance(outputs[0], Ticket)
        else None
    )

    print("Final Status:", status)
    print("New Dummy Sends:", after - before)
    print("Stored Sends:", after)

    passed = (
        status == "SENT"
        and outputs[0].ticket_id == saved["ticket_id"]
        and not result.get_request_info_events()
        and after == 1
        and after - before == (1 if before == 0 else 0)
    )

    print("[CHECK]", "PASS" if passed else "FAIL")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["start", "resume", "replay"]
    )

    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path("54-5-state")
    )

    args = parser.parse_args()

    asyncio.run(
        main(args.mode, args.state_dir.resolve())
    )