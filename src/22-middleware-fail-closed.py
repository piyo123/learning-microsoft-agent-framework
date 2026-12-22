
import asyncio
import json
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    MiddlewareFailure,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Function Tool
# --------------------------------------------------

STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}


@tool
def get_stock(product_id: str) -> dict:
    """Get stock information for a product ID."""

    print(f"[TOOL] Executing get_stock({product_id})")

    product = STOCK.get(product_id)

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
# 2. Simulated Authorization Service
# --------------------------------------------------

def check_authorization(product_id: str) -> bool:
    """
    Simulate an external authorization service.

    True  : Authorized
    False : Explicitly denied
    Error : Authorization could not be determined
    """

    if product_id == "B002":
        # Simulate authorization service failure.
        raise RuntimeError(
            "Authorization service is unavailable"
        )

    if product_id == "X999":
        return False

    return True


# --------------------------------------------------
# 3. Security Middleware
# --------------------------------------------------

async def security_middleware(
    context: FunctionInvocationContext,
    call_next: Callable[[], Awaitable[None]],
) -> None:

    if context.function.name != "get_stock":
        # ******************************************
        # 未知の Tool の場合は Agent 実行を中断する。
        # ******************************************
        raise MiddlewareFailure(
            "Unrecognized tool: security policy unavailable"
        )

    product_id = context.arguments.get("product_id")

    print(f"[SECURITY] Checking product: {product_id}")

    try:
        authorized = check_authorization(product_id)

    except Exception as exc:
        print("[SECURITY] Authorization service failure")

        # *********************************
        # 認可不能時は Tool 結果の結果を返さず
        # Agent 全体の実行を中断する。
        # *********************************
        raise MiddlewareFailure(
            "Authorization check failed. Aborting agent run."
        ) from exc

    if not authorized:
        print("[SECURITY] DENIED")

        # 明確に拒否された場合は Tool を実行せず、
        # 拒否結果を LLM へ返して会話を継続する。
        context.result = json.dumps(
            {
                "status": "forbidden",
                "product_id": product_id,
                "message": "この操作は許可されていません。",
            },
            ensure_ascii=False,
        )
        return

    print("[SECURITY] ALLOWED")

    # 認可が成功した場合だけ Tool を実行する。
    await call_next()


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

    return Agent(
        client=chat_client,
        name="SecurityAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock to check inventory. "
            "Call the tool for each inventory inquiry. "
            "If the tool returns a forbidden result, "
            "explain the denial without retrying. "
            "Never invent stock information."
        ),
        tools=[get_stock],
        middleware=[security_middleware],
    )


# --------------------------------------------------
# 5. Run Test Cases
# --------------------------------------------------

async def run_test(product_id: str) -> None:

    agent = create_agent()

    question = (
        f"商品{product_id}の在庫数を教えてください。"
    )

    print("\n" + "=" * 60)
    print(f"Test product: {product_id}")
    print(f"User: {question}")

    try:
        result = await agent.run(question)

        print("\n=== Agent Response ===")
        print(result.text)

    except MiddlewareFailure as exc:
        print("\n=== Agent Run Aborted ===")
        print(f"Exception: {type(exc).__name__}")
        print(f"Message: {exc}")

        # raise ... from exc で保持された原因
        if exc.__cause__ is not None:
            print(
                "Cause: "
                f"{type(exc.__cause__).__name__}: "
                f"{exc.__cause__}"
            )


async def main():
    await run_test("A001")  # Authorized
    await run_test("X999")  # Explicitly denied
    await run_test("B002")  # Authorization failure


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
