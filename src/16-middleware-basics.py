import asyncio
import os, json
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
    """Get the current stock quantity for a product."""

    print("[TOOL] Executing get_stock")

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
# 2. Agent Middleware
# --------------------------------------------------

async def agent_logging_middleware(
    context: AgentContext,
    call_next: Callable[[], Awaitable[None]],
) -> None:

    print("[AGENT MW] Before Agent")

    # Execute the next middleware or the agent itself.
    await call_next()

    print("[AGENT MW] After Agent")


# --------------------------------------------------
# 3. Function Middleware
# --------------------------------------------------

async def function_logging_middleware(
    context: FunctionInvocationContext,
    call_next: Callable[[], Awaitable[None]],
) -> None:

    print(f"[FUNCTION MW] Before Tool: {context.function.name}")
    print(f"[FUNCTION MW] Arguments: {context.arguments}")

    # Execute the next middleware or the actual tool.
    await call_next()

    print(f"[FUNCTION MW] After Tool: {context.function.name}")
    print(f"[FUNCTION MW] Result:")
    for item in context.result:
        content = getattr(item, "text", None)

        if content is not None:
            try:
                parsed = json.loads(content)
                print(json.dumps(parsed, ensure_ascii=False, indent=2))
            except json.JSONDecodeError:
                print(content)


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
        name="MiddlewareLearningAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use the get_stock tool when asked for inventory. "
            "Do not invent stock quantities."
        ),
        tools=[get_stock],
        middleware=[
            agent_logging_middleware,
            function_logging_middleware,
        ],
    )


# --------------------------------------------------
# 5. Main
# --------------------------------------------------

async def main():
    agent = create_agent()

    question = "商品A001の在庫数を教えてください。"

    print(f"User: {question}")

    result = await agent.run(question)

    print("\n=== Agent Response ===")
    print(result.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
