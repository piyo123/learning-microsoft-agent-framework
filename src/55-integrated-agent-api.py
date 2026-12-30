import argparse
import asyncio
import json
import os
import sqlite3
import sys
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from openai import AsyncOpenAI
from pydantic import BaseModel, Field, StrictBool
from agent_framework import FileCheckpointStorage, MCPStdioTool
from agent_framework.openai import OpenAIChatClient

from importlib import import_module

# インポートモジュール名が数字で始まるため import 方法を変える
# from 55_maf_workflow import Ticket, build_workflow
workflow_module = import_module("55_maf_workflow")
Ticket = workflow_module.Ticket
build_workflow = workflow_module.build_workflow

ROOT = Path(__file__).with_name("55-state")
DB = ROOT / "tickets.db"
CLIENT_STATE = ROOT / "client.json"
ROLES = {"alice": "publisher", "bob": "viewer"}


@contextmanager
def database():
    with closing(sqlite3.connect(DB)) as conn, conn:
        conn.row_factory = sqlite3.Row
        yield conn


def init_db():
    ROOT.mkdir(exist_ok=True)
    with database() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                status TEXT NOT NULL, draft TEXT,
                checkpoint_id TEXT, request_id TEXT, decision INTEGER
            );
            CREATE TABLE IF NOT EXISTS sent_answers (
                ticket_id TEXT PRIMARY KEY, owner TEXT NOT NULL, answer TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY, timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                actor TEXT, ticket_id TEXT, action TEXT, outcome TEXT
            );
        """)


def audit(actor, ticket_id, action, outcome, db=None):
    sql = "INSERT INTO audit(actor,ticket_id,action,outcome) VALUES (?,?,?,?)"
    values = (actor, ticket_id, action, outcome)
    if db is not None:
        db.execute(sql, values)
    else:
        with database() as conn:
            conn.execute(sql, values)
    print("[AUDIT]", actor, ticket_id, action, outcome)


def send_once(ticket):
    # ダミー送信と監査記録を同じトランザクションで確定する。
    values = (ticket.ticket_id, ticket.requested_by, ticket.draft["answer"])
    with database() as db:
        cursor = db.execute("""
            INSERT INTO sent_answers(ticket_id,owner,answer) VALUES (?,?,?)
            ON CONFLICT(ticket_id) DO NOTHING
        """, values)
        inserted = cursor.rowcount == 1
        saved = db.execute(
            "SELECT owner,answer FROM sent_answers WHERE ticket_id=?", (ticket.ticket_id,)
        ).fetchone()
        if tuple(saved) != values[1:]:
            raise RuntimeError("Idempotency key reused with different content")
        audit(ticket.requested_by, ticket.ticket_id, "DUMMY_SEND",
              "SENT" if inserted else "DUPLICATE_SKIPPED", db)
    return inserted


def owned_ticket(ticket_id, actor):
    # Session ID や Ticket ID だけではアクセスを許可しない。
    with database() as db:
        row = db.execute(
            "SELECT * FROM tickets WHERE ticket_id=? AND owner=?", (ticket_id, actor)
        ).fetchone()
    if row is None:
        audit(actor, ticket_id, "TICKET_ACCESS", "DENIED")
        raise HTTPException(404, "Ticket not found")
    return dict(row)


def view(ticket_id, actor):
    row = owned_ticket(ticket_id, actor)
    with database() as db:
        count = db.execute(
            "SELECT COUNT(*) FROM sent_answers WHERE ticket_id=?", (ticket_id,)
        ).fetchone()[0]
    return {
        "ticket_id": ticket_id, "owner": actor, "status": row["status"],
        "draft": json.loads(row["draft"]) if row["draft"] else None,
        "checkpoint_id": row["checkpoint_id"], "request_id": row["request_id"],
        "send_count": count,
    }


@asynccontextmanager
async def lifespan(app):
    init_db()
    server = Path(__file__).with_name("53-2-knowledge-mcp-server.py")
    async with (
        AsyncOpenAI(api_key=os.environ["AZURE_OPENAI_API_KEY"],
                    base_url=os.environ["AZURE_OPENAI_ENDPOINT"]) as openai_client,
        MCPStdioTool(name="ITKnowledge", command=sys.executable,
                     args=[str(server.resolve())], load_prompts=False) as knowledge,
    ):
        app.state.client = OpenAIChatClient(model="gpt-6.1-sol", async_client=openai_client)
        app.state.knowledge = knowledge
        app.state.instance_id = str(uuid4())
        app.state.lock = asyncio.Lock()
        yield


app = FastAPI(lifespan=lifespan)


def actor_from_header(x_demo_token: str = Header(default="")):
    # 学習用の固定認証情報。本番の認証・認可ではない。
    actor = {"alice-demo": "alice", "bob-demo": "bob"}.get(x_demo_token)
    if actor is None:
        raise HTTPException(401, "Invalid demo credential")
    return actor


class Inquiry(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class Approval(BaseModel):
    approved: StrictBool


def new_workflow(ticket_id):
    # 問い合わせ単位に Checkpoint を分離し、同じ Workflow 定義で再開する。
    checkpoint_dir = ROOT / "checkpoints" / ticket_id
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    storage = FileCheckpointStorage(
        checkpoint_dir,
        allowed_checkpoint_types=[f"{Ticket.__module__}:{Ticket.__qualname__}"],
    )
    workflow = build_workflow(
        app.state.client, app.state.knowledge, storage, ROLES, send_once, audit
    )
    return workflow, storage


def final_ticket(result, ticket_id, actor):
    outputs = result.get_outputs()
    if len(outputs) != 1 or not isinstance(outputs[0], Ticket):
        raise RuntimeError("Expected one final Ticket")
    ticket = outputs[0]
    if ticket.ticket_id != ticket_id or ticket.requested_by != actor:
        raise RuntimeError("Ticket mismatch")
    return ticket


@app.get("/health")
async def health():
    return {"instance_id": app.state.instance_id}


@app.post("/tickets", status_code=201)
async def create_ticket(body: Inquiry, actor: str = Depends(actor_from_header)):
    
    if not body.question.strip():
        raise HTTPException(422, "Question is blank")
    
    # 単一プロセス内でWorkflowの実行と状態更新を直列化する。
    async with app.state.lock:
        ticket = Ticket(str(uuid4()), body.question, actor)
        workflow, storage = new_workflow(ticket.ticket_id)
        audit(actor, ticket.ticket_id, "CREATE", "STARTED")
        result = await workflow.run(ticket)
        requests = result.get_request_info_events()
        checkpoint_id = request_id = None

        if requests:
            checkpoint = await storage.get_latest(workflow_name=workflow.name)

            if len(requests) != 1 or checkpoint is None:
                raise RuntimeError("Expected one pending approval")
            
            request_id = requests[0].request_id
            pending = checkpoint.pending_request_info_events[request_id].data
            
            if pending.ticket_id != ticket.ticket_id or pending.requested_by != actor:
                raise RuntimeError("Pending ticket mismatch")
            
            ticket = pending
            checkpoint_id = checkpoint.checkpoint_id
        
        else:
            ticket = final_ticket(result, ticket.ticket_id, actor)

        # HTTP 応答とは別に、承認対象と再開に必要な ID を永続化する。
        with database() as db:
            db.execute("INSERT INTO tickets VALUES (?,?,?,?,?,?,NULL)", (
                ticket.ticket_id, actor, ticket.status,
                json.dumps(ticket.draft, ensure_ascii=False), checkpoint_id, request_id,
            ))
            audit(actor, ticket.ticket_id, "WORKFLOW", ticket.status, db)

        return view(ticket.ticket_id, actor)


@app.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, actor: str = Depends(actor_from_header)):
    return view(ticket_id, actor)


@app.post("/tickets/{ticket_id}/approval")
async def approve(ticket_id: str, body: Approval, actor: str = Depends(actor_from_header)):

    async with app.state.lock:

        row = owned_ticket(ticket_id, actor)
        decision = int(body.approved)
        
        if row["decision"] is not None and row["decision"] != decision:
            raise HTTPException(409, "Approval decision already recorded")
        
        if row["status"] != "HUMAN_APPROVAL":
            if row["decision"] == decision:
                audit(actor, ticket_id, "APPROVAL_REPLAY", "RETURN_SAVED")
                return view(ticket_id, actor)
            
            raise HTTPException(409, "No pending approval")

        workflow, storage = new_workflow(ticket_id)
        checkpoint = await storage.load(row["checkpoint_id"])
        request = checkpoint.pending_request_info_events.get(row["request_id"]) if checkpoint else None

        if request is None:
            raise RuntimeError("Pending approval checkpoint missing")
        
        pending = request.data
        
        if (pending.ticket_id != ticket_id or pending.requested_by != actor
                or pending.draft != json.loads(row["draft"])):
            raise RuntimeError("Approval target mismatch")

        # 再開前に判断を保存。同じ判断は再試行でき、異なる判断は拒否する。
        with database() as db:
            db.execute("UPDATE tickets SET decision=? WHERE ticket_id=?", (decision, ticket_id))
            audit(actor, ticket_id, "APPROVAL", "APPROVED" if decision else "REJECTED", db)

        result = await workflow.run(
            checkpoint_id=row["checkpoint_id"],
            responses={row["request_id"]: body.approved},
        )

        ticket = final_ticket(result, ticket_id, actor)
        
        if result.get_request_info_events():
            raise RuntimeError("Unexpected pending approval")
        
        with database() as db:
            db.execute("UPDATE tickets SET status=? WHERE ticket_id=?", (ticket.status, ticket_id))
            audit(actor, ticket_id, "WORKFLOW", ticket.status, db)
        
        return view(ticket_id, actor)


@app.get("/tickets/{ticket_id}/audit")
async def get_audit(ticket_id: str, actor: str = Depends(actor_from_header)):
    owned_ticket(ticket_id, actor)
    with database() as db:
        return [dict(row) for row in db.execute(
            "SELECT * FROM audit WHERE ticket_id=? ORDER BY id", (ticket_id,)
        )]


def run_client(mode):
    with httpx.Client(base_url="http://127.0.0.1:8000", timeout=120) as client:
        def call(method, path, actor="alice", expected=200, **kwargs):
            response = client.request(method, path, headers={"X-Demo-Token": actor + "-demo"}, **kwargs)
            print(method, path, "->", response.status_code)
            print(json.dumps(response.json(), ensure_ascii=False, indent=2))
            if response.status_code != expected:
                raise RuntimeError(f"Expected HTTP {expected}")
            return response.json()

        instance = call("GET", "/health")["instance_id"]
        if mode == "first":
            saved = {"instance_id": instance}
            for actor in ("alice", "bob"):
                ticket = call("POST", "/tickets", actor, 201, json={
                    "question": "社内パスワードは何日ごとに変更が必要ですか？"
                })
                assert ticket["status"] == "HUMAN_APPROVAL" and ticket["send_count"] == 0
                saved[actor] = ticket
            CLIENT_STATE.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
            print("[CHECK] PASS - Stop and restart the server before resume")
        else:
            saved = json.loads(CLIENT_STATE.read_text(encoding="utf-8"))
            assert instance != saved["instance_id"], "Restart the server first"
            for actor, expected_status, expected_count in (
                ("alice", "SENT", 1), ("bob", "ACCESS_DENIED", 0),
            ):
                path = "/tickets/" + saved[actor]["ticket_id"]
                before = call("GET", path, actor)
                assert before["checkpoint_id"] == saved[actor]["checkpoint_id"]
                assert before["request_id"] == saved[actor]["request_id"]
                if actor == "alice":
                    call("GET", path, "bob", 404)
                after = call("POST", path + "/approval", actor, json={"approved": True})
                assert after["status"] == expected_status and after["send_count"] == expected_count
                replay = call("POST", path + "/approval", actor, json={"approved": True})
                assert replay == after
                call("POST", path + "/approval", actor, 409, json={"approved": False})
                call("GET", path + "/audit", actor)
            print("[CHECK] PASS - Restart, ownership, authorization and replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["server", "first", "resume"])
    args = parser.parse_args()
    if args.mode == "server":
        load_dotenv()
        uvicorn.run(app, host="127.0.0.1", port=8000)
    else:
        run_client(args.mode)
