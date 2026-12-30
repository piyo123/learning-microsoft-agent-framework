import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    AgentModeProvider,
    ChatContext,
    ChatMiddleware,
    FileSystemAgentFileStore,
    create_harness_agent,
    tool,
)
from agent_framework.openai import OpenAIChatClient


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


@tool
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    if unit_price < 0 or quantity <= 0:
        raise ValueError("Invalid unit price or quantity")

    total = unit_price * quantity
    print(f"[TOOL] calculate_total({unit_price}, {quantity}) = {total}")
    return total


class ChatLogger(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        
        # モデルへの入力と利用可能な Tool を観察するだけで、実行には介入しない
        self.count += 1
        options = context.options or {}

        print(f"\n[CHAT #{self.count}] Messages: {len(context.messages)}")
        print("Tools:", [t.name for t in (options.get("tools") or [])])
        
        for message in context.messages:
            content_types = [content.type for content in message.contents]
            print(f"  {message.role}: {content_types}")

        await call_next()
        
        print(f"[CHAT #{self.count}] Finish: {context.result.finish_reason}")
        
        # Harness が追加した Tool も含め、モデルが要求した Tool 名を表示する
        for message in context.result.messages:
            for content in message.contents:
                if content.type == "function_call":
                    print(f"  [CALL] {content.name}")


async def main(memory_dir: str) -> None:
    logger = ChatLogger()

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # 57-1と同じ業務 Tool を、標準 Harness の生成関数で組み立てる
        agent = create_harness_agent(
            client=chat_client,
            name="PurchaseAgent",
            agent_instructions="""
                You are a purchase information agent.
                Use get_stock and get_price for requested stock and unit price.
                Use calculate_total for every requested total.
                Use only values supplied by the user or obtained from tools,
                including tool results in the current session.
                If the product or unit price is unknown, ask for clarification.
                Do not place orders or reserve inventory.
                Answer in Japanese.
            """,
            tools=[get_stock, get_price, calculate_total],
            middleware=[logger],
            default_options={"store": False},

            # 既定の plan モードでは計画の承認を求める指示が入るため、今回は execute で比較する
            mode_provider=AgentModeProvider(default_mode="execute"),
            
            # 既存のメモリや外部検索を使用しないよう実験範囲を限定する
            file_memory_store=FileSystemAgentFileStore(Path(memory_dir)),

            disable_web_search=True,
        )

        print("=== Harness Configuration ===")
        print("Agent Type:", type(agent).__name__)
        print("Context Providers:", [type(p).__name__ for p in agent.context_providers])
        print("Middleware:", [type(m).__name__ for m in (agent.middleware or [])])
        print("Per-service-call history:", agent.require_per_service_call_history_persistence)
        print("Before-call compaction configured:", agent.compaction_strategy is not None)
        print("Telemetry Provider:", agent.otel_provider_name)

        question = (
            "商品A001を10台購入したいです。get_stockとget_priceで"
            "在庫数と単価を確認し、calculate_totalで合計金額を計算してください。"
        )

        follow_up = (
            "先ほどの商品を5台購入する場合の合計金額をcalculate_totalで確認してください。"
            "単価は再取得せず、既知の値を使用してください。単価が不明なら確認してください。"
        )

        session = agent.create_session()

        # 同じ Agent でも、Session を変えると会話履歴の境界が変わる
        cases = [
            ("1: Initial request", question, session),
            ("2: Same session", follow_up, session),
            ("3: New session", follow_up, agent.create_session()),
        ]

        for title, user_input, current_session in cases:
            print(f"\n=== {title} ===")
            print("Session ID:", current_session.session_id)
            print("User:", user_input)

            before = logger.count
            response = await agent.run(user_input, session=current_session)

            print("\n[FINAL RESPONSE]")
            print(response.text)
            print("Chat Calls:", logger.count - before)
            print("Mode State:", current_session.state.get("agent_mode"))

            # Todo の実データを確認する。履歴全体のダンプは行わない
            todos = current_session.state.get("todo", {}).get("items", [])
            for item in todos:
                print(f"  [TODO] {item['title']} | complete={item['is_complete']}")
            print("Todo Count:", len(todos))

            # 承認待ちが返った場合は次の依頼を送らずに終了する
            if response.user_input_requests:
                print("[STOP] Tool approval is required.")
                break


if __name__ == "__main__":
    load_dotenv()
    # 実験用の隔離された Memory Store。終了時に作成した一時データを削除する
    with TemporaryDirectory(prefix="57-2-memory-") as memory_dir:
        asyncio.run(main(memory_dir))
