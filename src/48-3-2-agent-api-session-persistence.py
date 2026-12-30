import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from agent_framework import Agent, AgentSession, tool
from agent_framework.openai import OpenAIChatClient


# 単一ユーザー・単一サーバープロセスのローカル学習用。
# 保存する JSON には会話情報が含まれる。本番の認証・暗号化は対象外。
SESSION_FILE = Path(__file__).with_name("48-3-2-session.json")
BASE_URL = "http://127.0.0.1:8000"


@tool
def get_stock(product_id: str) -> int | None:
    """Get the stock quantity for a product ID."""
    quantity = {"A001": 12, "A002": 20}.get(product_id)
    print(f"[TOOL] get_stock({product_id}) = {quantity}")
    return quantity


@tool
def get_price(product_id: str) -> int | None:
    """Get the unit price in JPY for a product ID."""
    price = {"A001": 150000, "A002": 35000}.get(product_id)
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


def load_session(agent: Agent) -> AgentSession:
    if SESSION_FILE.exists():
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        session = AgentSession.from_dict(data)
        print(f"[SESSION RESTORED] {session.session_id}")
    else:
        session = agent.create_session()
        print(f"[SESSION CREATED] {session.session_id}")

    return session


def save_session(session: AgentSession) -> None:
    data = session.to_dict()

    # 一時ファイルを書き終えてから、保存済みファイルを置き換える。
    temp_file = SESSION_FILE.with_suffix(".tmp")
    temp_file.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temp_file.replace(SESSION_FILE)
    print(f"[SESSION SAVED] {session.session_id} -> {SESSION_FILE.name}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv()

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        app.state.agent = Agent(
            client=chat_client,
            name="ProductInfoAgent",
            instructions=(
                "商品情報を案内するAgentです。"
                "会話履歴から商品IDを特定してください。"
                "在庫はget_stock、単価はget_priceで取得し、"
                "必要なToolだけを1回使用してください。"
                "商品が不明な場合は推測せず確認してください。"
                "日本語で回答してください。"
            ),
            tools=[get_stock, get_price],
            default_options={"store": False},
        )

        app.state.instance_id = str(uuid4())
        app.state.lock = asyncio.Lock()

        print(f"[STARTUP] Instance: {app.state.instance_id}")
        print(f"[STARTUP] Session file exists: {SESSION_FILE.exists()}")
        yield


app = FastAPI(lifespan=lifespan)


class RunRequest(BaseModel):
    question: str = Field(min_length=1)


@app.post("/agent/run")
async def run_agent(body: RunRequest):
    # 同一ファイルへの読み込み・Agent 実行・保存を直列化する。
    async with app.state.lock:
        restored = SESSION_FILE.exists()
        session = load_session(app.state.agent)

        result = await app.state.agent.run(
            body.question,
            session=session,
        )

        save_session(session)

        return {
            "server_instance_id": app.state.instance_id,
            "session_id": session.session_id,
            "restored_from_file": restored,
            "answer": result.text,
        }


async def run_client(mode: str):
    if mode == "first":
        question = "商品A001の在庫数をget_stockで確認してください。"
    else:
        question = "先ほど確認した商品の単価をget_priceで取得してください。"

    print(f"User: {question}")

    async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
        response = await client.post(
            f"{BASE_URL}/agent/run",
            json={"question": question},
        )

    response.raise_for_status()
    data = response.json()
    print(json.dumps(data, ensure_ascii=False, indent=2))

    expected_restored = mode == "resume"
    if data["restored_from_file"] != expected_restored:
        print("[CHECK] Unexpected session state. Check the JSON file.")
    else:
        print("[CHECK] Session source is as expected.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["server", "first", "resume"])
    args = parser.parse_args()

    if args.mode == "server":
        uvicorn.run(app, host="127.0.0.1", port=8000, workers=1)
    else:
        asyncio.run(run_client(args.mode))
