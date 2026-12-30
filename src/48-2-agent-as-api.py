import argparse
import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    FunctionInvocationContext,
    FunctionMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


HOST = "127.0.0.1"  # 認証未実装の学習用 API を外部に公開しない。
PORT = 8000
BASE_URL = f"http://{HOST}:{PORT}"
PRODUCTS = {
    "A001": {"stock": 12, "price": 150_000},
    "A002": {"stock": 20, "price": 35_000},
}


class AgentRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=1000)


class AgentReply(BaseModel):
    request_id: str
    session_id: str
    answer: str
    chat_calls: int
    tool_calls: int
    elapsed_seconds: float


@dataclass
class RunTrace:
    request_id: str
    chat_calls: int = 0
    tool_calls: int = 0

    def log(self, message: str) -> None:
        print(f"[{self.request_id}] {message}", flush=True)


class ChatLogger(ChatMiddleware):
    def __init__(self, trace: RunTrace) -> None:
        self.trace = trace

    async def process(
        self, context: ChatContext, call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.trace.chat_calls += 1
        number = self.trace.chat_calls
        self.trace.log(f"[CHAT #{number}] START | Messages: {len(context.messages)}")
        await call_next()
        self.trace.log(f"[CHAT #{number}] END")


class ToolLogger(FunctionMiddleware):
    def __init__(self, trace: RunTrace) -> None:
        self.trace = trace

    async def process(
        self, context: FunctionInvocationContext, call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.trace.tool_calls += 1
        number = self.trace.tool_calls
        self.trace.log(f"[TOOL #{number}] START | {context.function.name}")
        await call_next()
        self.trace.log(f"[TOOL #{number}] END | {context.function.name}")


def create_agent(chat_client: OpenAIChatClient, trace: RunTrace) -> Agent:
    # 各 HTTP リクエストの Agent と Middleware の観測状態を分ける。
    # Tool は読み取り専用のダミーデータだけを取り扱う。

    @tool
    def get_stock(product_id: str) -> int | None:
        """Get the available stock quantity for a product ID."""
        product = PRODUCTS.get(product_id)
        value = product["stock"] if product else None
        trace.log(f"[BUSINESS TOOL] get_stock -> {value}")
        return value

    @tool
    def get_price(product_id: str) -> int | None:
        """Get the unit price in JPY for a product ID."""
        product = PRODUCTS.get(product_id)
        value = product["price"] if product else None
        trace.log(f"[BUSINESS TOOL] get_price -> {value}")
        return value

    return Agent(
        client=chat_client,
        name="ProductInfoAgent",
        instructions=(
            "あなたは学習用の商品情報案内Agentです。"
            "在庫はget_stock、単価はget_priceを必ず使って取得してください。"
            "質問に必要なToolをそれぞれ1回使用し、結果だけから日本語で回答してください。"
            "Noneは商品が存在しないことを表します。推測や再試行はしないでください。"
            "注文、購入、在庫変更は行いません。"
        ),
        tools=[get_stock, get_price],
        middleware=[ChatLogger(trace), ToolLogger(trace)],
        default_options={"store": False},
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Web サーバーの起動時にクライアントを1回作成する。
    # HTTP リクエストごとに接続プールを新規作成する必要はない。

    load_dotenv()
    
    app.state.instance_id = str(uuid4())
    app.state.agent_runs = 0

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
    
        app.state.chat_client = OpenAIChatClient(
            model="gpt-6.1-sol", async_client=openai_client,
        )

        print(f"[LIFESPAN] STARTUP | PID={os.getpid()} | Instance={app.state.instance_id}", flush=True)
        print("[LIFESPAN] Shared OpenAI client created", flush=True)
        
        try:
            yield
        finally:
            print("[LIFESPAN] SHUTDOWN | Closing OpenAI client", flush=True)
    
    print("[LIFESPAN] OpenAI client closed", flush=True)


app = FastAPI(title="48-2 Product Agent API", lifespan=lifespan)


@app.middleware("http")
async def log_http(request: Request, call_next):

    # クライアントが指定した ID を信用せず、サーバーで Request ID を採番する。
    request_id = str(uuid4())
    request.state.request_id = request_id
    started = time.perf_counter()
    
    print(f"[{request_id}] [HTTP IN] {request.method} {request.url.path}", flush=True)

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    elapsed = time.perf_counter() - started
    
    print(f"[{request_id}] [HTTP OUT] Status={response.status_code} | {elapsed:.3f}s", flush=True)

    return response


@app.get("/health")
async def health(request: Request) -> dict:
    # モデルを呼び出さずアプリケーションの稼働状態だけを確認する。
    return {
        "status": "ok",
        "instance_id": request.app.state.instance_id,
        "agent_runs": request.app.state.agent_runs,
    }


@app.post("/agent/run", response_model=AgentReply)
async def run_agent(body: AgentRequest, request: Request) -> AgentReply:
    trace = RunTrace(request.state.request_id)
    started = time.perf_counter()
    agent = create_agent(request.app.state.chat_client, trace)
    session = agent.create_session()

    # 本プログラム(48-2)では Session をリクエスト間で永続化しない。48-3で扱う。
    request.app.state.agent_runs += 1

    trace.log(f"[AGENT RUN] START | Session={session.session_id}")

    try:

        # アプリ側の時間制限。外部サービスで処理が停止したことまでは保証しない。
        result = await asyncio.wait_for(agent.run(body.question, session=session), timeout=60)

    except TimeoutError:
        trace.log("[AGENT RUN] TIMEOUT")
        raise HTTPException(status_code=504, detail="Agent execution timed out.") from None
    
    except Exception as exc:
        # 外部 API のエラー詳細や資格情報をレスポンスに含めない。
        trace.log(f"[AGENT RUN] FAILED | {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="Agent execution failed.") from None
    
    elapsed = time.perf_counter() - started
    
    trace.log(f"[AGENT RUN] END | Chats={trace.chat_calls} | Tools={trace.tool_calls} | {elapsed:.3f}s")
    
    return AgentReply(
        request_id=trace.request_id,
        session_id=str(session.session_id),
        answer=result.text or "",
        chat_calls=trace.chat_calls,
        tool_calls=trace.tool_calls,
        elapsed_seconds=round(elapsed, 3),
    )


def run_client() -> None:
    print("=== API Client ===")

    with httpx.Client(base_url=BASE_URL, timeout=75, trust_env=False) as client:

        before = client.get("/health")
        before.raise_for_status()
        initial = before.json()
        print("[HEALTH BEFORE]", initial)

        cases = [
            ("1: Stock and price", {"question": "商品A001の在庫数と単価をget_stockとget_priceで確認してください。"}, 200),
            ("2: Another product", {"question": "商品A002の在庫数と単価をget_stockとget_priceで確認してください。"}, 200),
            ("3: Missing question", {}, 422),
            ("4: Blank question", {"question": "   "}, 422),
        ]

        results = []
        sessions = []

        for title, payload, expected in cases:
            print("\n" + "=" * 60)
            print(f"Case: {title}")
            print("[HTTP REQUEST] POST /agent/run")
            print(json.dumps(payload, ensure_ascii=False))

            response = client.post("/agent/run", json=payload)
            
            print(f"[HTTP RESPONSE] Status={response.status_code}")
            print(f"X-Request-ID: {response.headers.get('X-Request-ID')}")

            data = response.json()
            
            print(json.dumps(data, ensure_ascii=False, indent=2))
            
            passed = response.status_code == expected and bool(response.headers.get("X-Request-ID"))
            
            if expected == 200 and response.status_code == 200:
                passed = passed and data["request_id"] == response.headers.get("X-Request-ID")
                passed = passed and data["tool_calls"] == 2 and data["chat_calls"] >= 1
                sessions.append(data["session_id"])

            results.append(passed)
            
            print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")
        
        after = client.get("/health")
        after.raise_for_status()
        final = after.json()
        
        print("\n[HEALTH AFTER]", final)
        
        same_instance = final["instance_id"] == initial["instance_id"]
        run_delta = final["agent_runs"] - initial["agent_runs"]
        unique_sessions = len(sessions) == 2 and len(set(sessions)) == 2
        
        print("\n=== Experiment Summary ===")
        print(f"Cases Passed: {sum(results)}/{len(results)}")
        print(f"Same Server Instance: {same_instance}")
        print(f"Agent Runs Added: {run_delta} (expected: 2)")
        print(f"Distinct Sessions: {unique_sessions}")

        passed = all(results) and same_instance and run_delta == 2 and unique_sessions
        
        print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")
        print("Note: Validate the factual answers separately; this checks execution and HTTP boundaries.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Local-only Agent API learning experiment")
    parser.add_argument("mode", choices=["server", "client"])
    args = parser.parse_args()

    if args.mode == "server":
        uvicorn.run(app, host=HOST, port=PORT, workers=1)
    else:
        run_client()
