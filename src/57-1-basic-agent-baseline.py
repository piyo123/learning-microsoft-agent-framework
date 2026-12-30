import asyncio
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, ChatContext, ChatMiddleware, tool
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
        
        # モデルへの入力と利用可能な Tool を観察するだけで、実行には介入しない。
        self.count += 1
        options = context.options or {}

        print(f"\n[CHAT #{self.count}] Messages: {len(context.messages)}")
        print("Tools:", [t.name for t in (options.get("tools") or [])])
        
        for message in context.messages:
            content_types = [content.type for content in message.contents]
            print(f"  {message.role}: {content_types}")

        await call_next()

        print(f"[CHAT #{self.count}] Finish: {context.result.finish_reason}")


async def main() -> None:
    logger = ChatLogger()

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # Basic Agent でも標準の Function Calling Loop と Session を利用できる。
        agent = Agent(
            client=chat_client,
            name="PurchaseAgent",
            instructions="""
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
        )

        question = (
            "商品A001を10台購入したいです。get_stockとget_priceで"
            "在庫数と単価を確認し、calculate_totalで合計金額を計算してください。"
        )

        follow_up = (
            "先ほどの商品を5台購入する場合の合計金額をcalculate_totalで確認してください。"
            "単価は再取得せず、既知の値を使用してください。単価が不明なら確認してください。"
        )

        session = agent.create_session()

        # 同じ Agent でも、Session を変えると会話履歴の境界が変わる。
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


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
