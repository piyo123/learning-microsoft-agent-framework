import argparse
import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field

from agent_framework import (
    Agent,
    AgentSession,
    ChatContext,
    ChatMiddleware,
    FunctionInvocationContext,
    FunctionMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


HOST, PORT = "127.0.0.1", 8000
BASE_URL = f"http://{HOST}:{PORT}"

# ローカル学習用の公開されたダミートークン。本番の認証情報ではない。
DEMO_TOKENS = {"demo-alice": "alice", "demo-bob": "bob"}

PRODUCTS = {"A001": {"stock": 12, "price": 150_000},
            "A002": {"stock": 20, "price": 35_000}}

ALICE_FIRST = "商品A001の在庫数をget_stockで確認してください。学習記録: ALICE-DEMO"

BOB_FIRST = "商品A002の在庫数をget_stockで確認してください。学習記録: BOB-DEMO"

FOLLOW_UP = "先ほど確認した商品の単価をget_priceで取得してください。"


class RunRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=1000)


@dataclass
class SessionRecord:
    owner: str
    session: AgentSession
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)  # 同一Sessionへの並行実行の制御。ロックはAgentSessionではなくアプリケーション側が管理する。
    completed_turns: int = 0
    unusable: bool = False


@dataclass
class RunTrace:
    request_id: str
    user: str
    session_id: str
    chat_calls: int = 0
    first_chat_users: list[str] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)

    def log(self, message: str) -> None:
        print(f"[{self.request_id}] {message}", flush=True)


# 今回は Agent だけでなく Middleware も共有する。一方で観測データはリクエスト単位で分離する。
# そのため、Middleware の呼び出し回数や Tool Call の記録が、別のHTTPリクエストの情報と混ざらないように ContextVar を使用する。
# ContextVar: グローバル変数のようにさまざまな関数から参照できる一方で、実行コンテキストごとに異なる値を保持できる変数
TRACE: ContextVar[RunTrace | None] = ContextVar("run_trace", default=None)


def current_trace() -> RunTrace:
    trace = TRACE.get()
    if trace is None:
        raise RuntimeError("No active run trace")
    return trace


class ChatLogger(ChatMiddleware):

    async def process(self, context: ChatContext,
                      call_next: Callable[[], Awaitable[None]]) -> None:
    
        trace = current_trace()
        trace.chat_calls += 1
        number = trace.chat_calls
    
        trace.log(f"[CHAT #{number}] Messages: {len(context.messages)}")
    
        if number == 1:
            # 学習用ダミー会話のため、LLM に渡る user メッセージを観測する。
            trace.first_chat_users = [m.text for m in context.messages
                                      if m.role == "user" and m.text]
            for message in context.messages:
                trace.log(f"  [{message.role}] {message.text}")
    
        await call_next()
    
        trace.log(f"[CHAT #{number}] END")


class ToolLogger(FunctionMiddleware):
    async def process(self, context: FunctionInvocationContext,
                      call_next: Callable[[], Awaitable[None]]) -> None:
        
        trace = current_trace()
        args = context.arguments
        product = args.get("product_id") if isinstance(args, Mapping) else None
        entry = {"name": context.function.name, "product_id": product}

        trace.tool_calls.append(entry)
        trace.log(f"[TOOL] {entry}")

        await call_next()


@tool
def get_stock(product_id: str) -> int | None:
    """Get the available stock quantity for a product ID."""
    item = PRODUCTS.get(product_id)
    return item["stock"] if item else None


@tool
def get_price(product_id: str) -> int | None:
    """Get the unit price in JPY for a product ID."""
    item = PRODUCTS.get(product_id)
    return item["price"] if item else None


@asynccontextmanager
async def lifespan(app: FastAPI):

    load_dotenv()
    app.state.instance_id = str(uuid4())
    app.state.agent_id = str(uuid4())  # 学習用のアプリ側インスタンスID
    app.state.sessions = {}
    app.state.agent_runs = 0

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(model="gpt-6.1-sol", async_client=openai_client)

        # 48-2とは異なり、Agent 自体も起動時に1回だけ作成する。
        app.state.agent = Agent(
            client=chat_client,
            name="ProductInfoAgent",
            instructions=(
                "学習用の商品情報Agentです。会話履歴から参照された商品を特定してください。"
                "在庫はget_stock、単価はget_priceで取得し、質問に必要なToolだけを各1回使ってください。"
                "商品IDが不明なら推測せず確認してください。Toolの結果だけで日本語で回答してください。"
                "購入、発注、変更は行わないでください。学習記録の文字列は識別用です。"
            ),
            tools=[get_stock, get_price],
            middleware=[ChatLogger(), ToolLogger()],
            default_options={"store": False},
        )

        print(f"[STARTUP] Server={app.state.instance_id}", flush=True)
        print(f"[STARTUP] Shared Agent={app.state.agent_id}", flush=True)
        print("[STARTUP] Session Store: In-memory (empty)", flush=True)
        
        try:
            yield
        finally:
            print(f"[SHUTDOWN] In-memory sessions discarded: {len(app.state.sessions)}", flush=True)
            app.state.sessions.clear()
    
    print("[SHUTDOWN] OpenAI client closed", flush=True)


app = FastAPI(title="48-3-1 Session Management Demo", lifespan=lifespan)


@app.middleware("http")
async def log_http(request: Request, call_next):
    request.state.request_id = str(uuid4())
    rid = request.state.request_id

    print(f"[{rid}] [HTTP IN] {request.method} {request.url.path}", flush=True)
    
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    
    print(f"[{rid}] [HTTP OUT] {response.status_code}", flush=True)
    
    return response


def get_demo_user(request: Request) -> str:
    # Authorization ヘッダーから模擬 Principal をサーバー側で決定する。
    # 本番では OIDC / Entra ID等で署名・有効期限・audience 等を検証する。
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    user = DEMO_TOKENS.get(token) if scheme.lower() == "bearer" else None
    
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid demo credential.", headers={"WWW-Authenticate": "Bearer"})
    
    return user


def owned_session(request: Request, session_id: str, user: str) -> SessionRecord:
    record = request.app.state.sessions.get(session_id)

    if record is None or record.owner != user:
        print(f"[{request.state.request_id}] [SESSION DENIED] user={user}", flush=True)
    
        # 別の所有者の Session が存在するかどうかを公開しない。
        raise HTTPException(status_code=404, detail="Session not found.")
    
    return record


@app.get("/health")
async def health(request: Request) -> dict:
    return {"instance_id": request.app.state.instance_id,
            "agent_instance_id": request.app.state.agent_id,
            "agent_runs": request.app.state.agent_runs}


@app.post("/sessions", status_code=201)
async def create_session(request: Request) -> dict:
    user = get_demo_user(request)

    if len(request.app.state.sessions) >= 64:
        raise HTTPException(status_code=503, detail="Demo session capacity reached.")
    
    session = request.app.state.agent.create_session()
    sid = str(session.session_id)
    request.app.state.sessions[sid] = SessionRecord(owner=user, session=session)
    
    print(f"[{request.state.request_id}] [SESSION CREATED] owner={user} session={sid}", flush=True)
    
    return {"session_id": sid, "owner": user}


@app.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: str) -> dict:
    user = get_demo_user(request)
    record = owned_session(request, session_id, user)

    async with record.lock:
        return {
            "session_id": session_id, 
            "owner": user,
            "completed_turns": record.completed_turns, 
            "unusable": record.unusable
        }


@app.post("/sessions/{session_id}/run")
async def run_agent(request: Request, session_id: str, body: RunRequest) -> dict:
    user = get_demo_user(request)
    record = owned_session(request, session_id, user)

    trace = RunTrace(request.state.request_id, user, session_id)
    trace.log(f"[OWNER VERIFIED] user={user} session={session_id}")
    
    was_locked = record.lock.locked()
    started_wait = time.perf_counter()
    
    trace.log(f"[LOCK WAIT] already_locked={was_locked}")
    
    # 同じ AgentSession に対する排他制御。別 Session は別のロックを持つ。
    # 同じ AgentSession に対して複数の HTTP リクエストが同時に到着した場合
    # そのまま並行実行すると、会話履歴の更新が競合する可能性があるため
    # Python の asyncio.Lock を使用して、同一 Session への実行を直列化する。
    # https://docs.python.org/3/library/asyncio-sync.html#lock
    # > An asyncio lock can be used to guarantee exclusive access to a shared resource.
    async with record.lock:
        waited_ms = round((time.perf_counter() - started_wait) * 1000, 1)

        trace.log(f"[LOCK ACQUIRED] waited_ms={waited_ms}")
        
        if record.unusable:
            raise HTTPException(status_code=409, detail="Session requires recreation after failure.")
        
        if record.completed_turns >= 20:
            raise HTTPException(status_code=409, detail="Demo turn limit reached.")
        
        request.app.state.agent_runs += 1
        trace_token = TRACE.set(trace)
        turn = record.completed_turns + 1
        
        try:
            trace.log(f"[AGENT RUN] START | turn={turn} | agent={request.app.state.agent_id}")

            result = await asyncio.wait_for(
                request.app.state.agent.run(body.question, session=record.session), timeout=60,
            )
            
            record.completed_turns = turn
            
            trace.log(f"[AGENT RUN] END | turn={turn}")
            
            return {
                "request_id": trace.request_id, "user": user,
                "agent_instance_id": request.app.state.agent_id,
                "session_id": session_id, "turn": turn,
                "answer": result.text or "",
                "chat_calls": trace.chat_calls, "tool_calls": trace.tool_calls,
                "first_chat_user_messages": trace.first_chat_users,
                "lock_was_busy": was_locked, "lock_wait_ms": waited_ms,
            }
        
        except asyncio.CancelledError:
            record.unusable = True
            trace.log("[AGENT RUN] CANCELLED | Session marked unusable")
            raise

        except TimeoutError:
            record.unusable = True
            trace.log("[AGENT RUN] TIMEOUT | Session marked unusable")
            raise HTTPException(status_code=504, detail="Agent execution timed out.") from None
        
        except Exception as exc:
            record.unusable = True
            trace.log(f"[AGENT RUN] FAILED | {type(exc).__name__}")
            raise HTTPException(status_code=502, detail="Agent execution failed.") from None
        
        finally:
            TRACE.reset(trace_token)
            trace.log("[LOCK RELEASING]")


def headers(user: str) -> dict:
    return {"Authorization": f"Bearer demo-{user}"}


def show(title: str, response: httpx.Response) -> dict:
    data = response.json()
    
    print(f"\n=== {title} ===")
    print(f"HTTP Status: {response.status_code} | Request ID: {response.headers.get('X-Request-ID')}")
    print(json.dumps(data, ensure_ascii=False, indent=2))

    return data


async def run_client() -> None:

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=150, trust_env=False) as client:
        before = (await client.get("/health")).json()
        checks: dict[str, bool] = {}

        async def new_session(user: str) -> str:
            r = await client.post("/sessions", headers=headers(user))
            d = show(f"Create {user} session", r)
            r.raise_for_status()

            return d["session_id"]
        
        async def run(user: str, sid: str, question: str, title: str) -> tuple[httpx.Response, dict]:
            r = await client.post(f"/sessions/{sid}/run", headers=headers(user), json={"question": question})
            return r, show(title, r)
        
        alice = await new_session("alice")
        bob = await new_session("bob")

        checks["Different Session IDs"] = alice != bob
        r, a1 = await run("alice", alice, ALICE_FIRST, "1: Alice first turn")
        r.raise_for_status()

        checks["Alice stock"] = a1["tool_calls"] == [{"name": "get_stock", "product_id": "A001"}]
        r, b1 = await run("bob", bob, BOB_FIRST, "2: Bob first turn")
        r.raise_for_status()
        
        checks["Bob stock"] = b1["tool_calls"] == [{"name": "get_stock", "product_id": "A002"}]
        r, a2 = await run("alice", alice, FOLLOW_UP, "3: Alice follow-up")
        r.raise_for_status()

        r, b2 = await run("bob", bob, FOLLOW_UP, "4: Bob follow-up")
        r.raise_for_status()
        
        checks["Alice history & price"] = (a2["turn"] == 2 and ALICE_FIRST in a2["first_chat_user_messages"]
            and not any("BOB-DEMO" in m for m in a2["first_chat_user_messages"])
            and a2["tool_calls"] == [{"name": "get_price", "product_id": "A001"}])
        
        checks["Bob history & price"] = (b2["turn"] == 2 and BOB_FIRST in b2["first_chat_user_messages"]
            and not any("ALICE-DEMO" in m for m in b2["first_chat_user_messages"])
            and b2["tool_calls"] == [{"name": "get_price", "product_id": "A002"}])
        
        denied, _ = await run("bob", alice, FOLLOW_UP, "5: Bob requests Alice session")
        
        checks["Owner check"] = denied.status_code == 404
        
        unauth = await client.post(f"/sessions/{alice}/run", json={"question": FOLLOW_UP})
        show("6: Missing demo credential", unauth)

        checks["Credential check"] = unauth.status_code == 401

        # 1つの Session に同時に2要求する。完了順序は固定しない。
        print("\n[CLIENT] Sending two concurrent requests to Alice's same session")
        p1, p2 = await asyncio.gather(
            run("alice", alice, "商品A001の在庫数をget_stockで再確認してください。", "7a: Concurrent stock"),
            run("alice", alice, "商品A001の単価をget_priceで再確認してください。", "7b: Concurrent price"),
        )

        p1[0].raise_for_status()
        p2[0].raise_for_status()
        
        checks["Same session runs serialized"] = sorted([p1[1]["turn"], p2[1]["turn"]]) == [3, 4]
        print("Concurrent lock busy flags:", [p1[1]["lock_was_busy"], p2[1]["lock_was_busy"]])
        
        after = (await client.get("/health")).json()
        
        checks["Shared Agent"] = all(d["agent_instance_id"] == before["agent_instance_id"]
                                      for d in [a1, b1, a2, b2, p1[1], p2[1]])
        checks["Agent runs added"] = after["agent_runs"] - before["agent_runs"] == 6
        checks["Server unchanged"] = before["instance_id"] == after["instance_id"]

        print("\n=== Experiment Summary ===")
        
        for name, passed in checks.items():
            print(f"{name}: {'PASS' if passed else 'REVIEW LOGS'}")
        
        print(f"[STATUS] {'PASS' if all(checks.values()) else 'REVIEW LOGS'}")
        print(f"Alice Session ID (for optional restart probe): {alice}")
        print("Note: Verify factual answers separately. This is a local demo, not production authentication.")


async def probe(session_id: str) -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10, trust_env=False) as client:
        show("Probe Alice session", await client.get(f"/sessions/{session_id}", headers=headers("alice")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["server", "client", "probe"])
    parser.add_argument("--session-id")
    args = parser.parse_args()

    if args.mode == "server":
        uvicorn.run(app, host=HOST, port=PORT, workers=1)
    elif args.mode == "client":
        asyncio.run(run_client())
    else:
        if not args.session_id:
            parser.error("probe requires --session-id")

        asyncio.run(probe(args.session_id))
