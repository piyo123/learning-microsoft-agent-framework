import asyncio
import json
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentContext,
    FunctionInvocationContext,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Function Tool
# --------------------------------------------------

@tool(
    name="get_stock",
    description="Get the current stock quantity for a product ID.",
)
def get_stock(product_id: str) -> dict:
    """Get stock for a product ID."""

    print("        [TOOL] Executing get_stock")

    stock = {
        "A001": {"name": "ノートPC", "quantity": 12},
        "B002": {"name": "モニター", "quantity": 5},
    }

    product = stock.get(product_id)

    if product is None:
        return {"found": False, "product_id": product_id}

    return {
        "found": True,
        "product_id": product_id,
        **product,
    }


# --------------------------------------------------
# 2. Agent Middleware Factory
# --------------------------------------------------

def create_agent_middleware(name: str):

    async def middleware(
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        print(f"[AGENT MW {name}] Before")

        await call_next()

        print(f"[AGENT MW {name}] After")

    return middleware


# --------------------------------------------------
# 3. Function Middleware Factory
# --------------------------------------------------

def create_function_middleware(name: str):

    async def middleware(
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        print(
            f"[FUNCTION MW {name}] Before: "
            f"{context.function.name}"
        )

        await call_next()

        print(
            f"[FUNCTION MW {name}] After: "
            f"{context.function.name}"
        )

    return middleware


# --------------------------------------------------
# 4. Agent Factory
# --------------------------------------------------

def create_agent() -> Agent:

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"], # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    # Toolの並列実行を制御する。
    # True（既定値）: 同じLLM応答に含まれる複数のTool Callを並行実行する。
    # False: 複数のTool Callを逐次実行する。
    #
    # この設定はAgent Framework側でのTool実行方法を制御する。
    # LLMが1回の応答で複数のTool Callを生成できるかどうかとは別の設定。
    chat_client.function_invocation_configuration[
        "allow_concurrent_invocation"
    ] = True  # Default: True

    return Agent(
        client=chat_client,
        name="MiddlewareChainAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock to answer inventory questions. "
            "Do not invent stock quantities."
        ),
        tools=[get_stock],
        middleware=[
            create_agent_middleware("A"),
            create_agent_middleware("B"),
            create_function_middleware("C"),
            create_function_middleware("D"),
        ],
    )


# --------------------------------------------------
# 5. Main
# --------------------------------------------------

async def main():

    agent = create_agent()

    question = "商品A001の在庫数を教えてください。"

    print(f"User: {question}\n")

    result = await agent.run(question)

    print("\n=== Agent Response ===")
    print(result.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
