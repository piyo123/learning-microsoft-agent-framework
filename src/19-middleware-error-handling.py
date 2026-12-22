import asyncio
import json
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Function Tool
# --------------------------------------------------

@tool(
    name="get_stock",
    description="Get stock information for a product ID.",
)
def get_stock(product_id: str) -> dict:
    """Get stock for product A001 or B002."""

    print(f"[TOOL] Executing get_stock({product_id})")

    # Simulate an external service failure.
    if product_id == "B002":
        print("[TOOL] Simulating TimeoutError")
        raise TimeoutError("Inventory service timed out")

    stock = {
        "A001": {"name": "ノートPC", "quantity": 12},
    }

    product = stock.get(product_id)

    if product is None:
        return {
            "found": False,
            "product_id": product_id,
        }

    return {
        "found": True,
        "product_id": product_id,
        **product,
    }


# --------------------------------------------------
# 2. Validation and Exception Middleware
# --------------------------------------------------

async def stock_validation_middleware(
    context: FunctionInvocationContext,
    call_next: Callable[[], Awaitable[None]],
) -> None:

    function_name = context.function.name

    if function_name != "get_stock":
        await call_next()
        return

    product_id = context.arguments.get("product_id")

    print(f"[MW] Validating product_id: {product_id}")

    # Reject unknown or invalid product IDs.
    allowed_ids = {"A001", "B002"}

    if product_id not in allowed_ids:
        print("[MW] BLOCKED: Invalid product ID")

        # Return an error result without executing the tool.
        context.result = json.dumps(
            {
                "status": "rejected",
                "product_id": product_id,
                "message": "許可されていない商品IDです。",
            },
            ensure_ascii=False,
        )
        return

    print("[MW] Validation passed")

    try:
        # Continue to the actual function.
        await call_next()

        print("[MW] Tool completed successfully")

    except TimeoutError:
        print("[MW] Caught TimeoutError")

        # Replace the exception with a safe tool result.
        context.result = json.dumps(
            {
                "status": "error",
                "product_id": product_id,
                "message": (
                    "在庫管理サービスがタイムアウトしました。"
                    "在庫数は確認できません。"
                ),
            },
            ensure_ascii=False,
        )

        print("[MW] Fallback result returned")


# --------------------------------------------------
# 3. Agent Factory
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
        name="StockValidationAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock when asked about inventory. "
            "Call the tool once for each requested product. "
            "If the tool reports an error or rejection, "
            "explain it without guessing stock quantities."
        ),
        tools=[get_stock],
        middleware=[stock_validation_middleware],
    )


# --------------------------------------------------
# 4. Run Test Cases
# --------------------------------------------------

async def run_test(product_id: str) -> None:

    # Use a new agent for each independent test.
    agent = create_agent()

    question = f"商品{product_id}の在庫数を教えてください。"

    print("\n" + "=" * 60)
    print(f"Test product: {product_id}")
    print(f"User: {question}")

    try:
        result = await agent.run(question)

        print("\n=== Agent Response ===")
        print(result.text)

    except Exception as exc:
        print("\n=== Unhandled Exception ===")
        print(f"{type(exc).__name__}: {exc}")


async def main():
    await run_test("A001")  # Normal execution
    await run_test("X999")  # Rejected by middleware
    await run_test("B002")  # Timeout in the tool


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
