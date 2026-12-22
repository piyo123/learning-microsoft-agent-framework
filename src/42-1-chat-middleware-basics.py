import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Sequence

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentContext,
    AgentMiddleware,
    ChatContext,
    ChatMiddleware,
    ChatResponse,
    FunctionInvocationContext,
    FunctionMiddleware,
    Message,
    tool,
)
from agent_framework.openai import OpenAIChatClient


def print_messages(messages: Sequence[Message]) -> None:
    # Framework内部のMessage / Contentを観測する。
    # HTTPリクエストのJSONそのものではない。
    for number, message in enumerate(messages, start=1):
        print(f"  Message #{number}: role={message.role}")

        for content in message.contents:
            if content.type == "text":
                print(f"    [text] {content.text}")

            elif content.type == "function_call":
                print(
                    f"    [function_call] name={content.name}, "
                    f"call_id={content.call_id}"
                )
                print(f"      arguments={content.arguments}")

            elif content.type == "function_result":
                print(
                    f"    [function_result] call_id={content.call_id}, "
                    f"result={content.result}"
                )

            else:
                # その他のContentの詳細は今回は表示しない。
                print(f"    [{content.type}]")


class AgentLoggingMiddleware(AgentMiddleware):
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1

        print(f"\n[AGENT #{self.count}] START")

        await call_next()

        print(f"\n[AGENT #{self.count}] END")


class ChatLoggingMiddleware(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        number = self.count

        print(f"\n[CHAT #{number}] REQUEST")
        print(f"Client: {type(context.client).__name__}")
        print(f"Stream: {context.stream}")

        options = context.options or {}

        print(f"Option Keys: {list(options.keys())}")
        print(f"Store: {options.get('store')}")
        print(f"Instructions: {options.get('instructions')}")
        print(f"Message Count: {len(context.messages)}")

        print("Input Messages:")
        print_messages(context.messages)

        # 次の ChatMiddleware またはモデル呼び出しに制御を渡す。
        await call_next()

        print(f"\n[CHAT #{number}] RESPONSE")

        # 今回は非ストリーミング実行を観測する。
        if isinstance(context.result, ChatResponse):
            response = context.result

            print(f"Response ID: {response.response_id}")
            print(f"Model: {response.model}")
            print(f"Finish Reason: {response.finish_reason}")

            print("Output Messages:")
            print_messages(response.messages)

            print("Usage Details:")
            print(json.dumps(
                response.usage_details,
                ensure_ascii=False,
                indent=2,
            ))


class ToolLoggingMiddleware(FunctionMiddleware):
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        number = self.count

        print(
            f"\n[FUNCTION #{number}] START: "
            f"{context.function.name}"
        )
        print(f"Arguments: {context.arguments}")

        await call_next()

        print(
            f"[FUNCTION #{number}] END: "
            f"{context.function.name}"
        )


@tool
def get_price(product_id: str) -> int:
    """Get the unit price of a product in JPY."""

    if product_id != "A001":
        raise ValueError("Unknown product ID")

    price = 150_000

    print(f"[TOOL] get_price({product_id}) = {price:,}")

    return price


@tool
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total purchase price in JPY."""

    total = unit_price * quantity

    print(
        f"[TOOL] calculate_total({unit_price:,}, "
        f"{quantity}) = {total:,}"
    )

    return total


async def main() -> None:
    # OpenAI SDKでAzure OpenAI v1 APIへ接続する。
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        agent_logger = AgentLoggingMiddleware()
        chat_logger = ChatLoggingMiddleware()
        tool_logger = ToolLoggingMiddleware()

        agent = Agent(
            client=chat_client,
            name="PurchaseAgent",
            instructions=(
                "あなたは商品購入金額を確認するAgentです。"
                "まずget_priceを使用して単価を取得してください。"
                "get_priceの結果を受け取ってから、その実際の単価と"
                "購入希望数をcalculate_totalに渡してください。"
                "必要な値を推測したり自分で計算したりせず、"
                "両方のToolの結果に基づいて日本語で回答してください。"
            ),
            tools=[
                get_price,
                calculate_total,
            ],
            middleware=[
                agent_logger,
                chat_logger,
                tool_logger,
            ],
            default_options={"store": False},
        )

        session = agent.create_session()

        user_input = (
            "商品A001を10台購入する場合の単価と"
            "合計金額を教えてください。"
        )

        print("=== User Input ===")
        print(user_input)

        result = await agent.run(
            user_input,
            session=session,
        )

        print("\n=== Final Agent Response ===")
        print(result.text)

        print("\n=== Middleware Execution Summary ===")
        print(f"Agent Middleware Calls: {agent_logger.count}")
        print(f"Chat Middleware Calls: {chat_logger.count}")
        print(f"Function Middleware Calls: {tool_logger.count}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())