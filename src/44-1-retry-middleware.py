import asyncio
import os
from collections.abc import Awaitable, Callable
from time import perf_counter

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    FunctionMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


class StockServiceTimeout(TimeoutError):
    """模擬在庫サービスの一時的な障害。"""


class ProductNotFoundError(Exception):
    """商品が存在しない（再試行しても解決しない）。"""


def create_stock_tool():
    # ケースごとに独立したカウンターを持つ Tool を生成する。
    attempts: dict[str, int] = {}

    @tool
    async def get_stock(product_id: str) -> dict:
        """Get the current stock quantity for a product ID."""

        attempt = attempts.get(product_id, 0) + 1
        attempts[product_id] = attempt

        print(
            f"[TOOL] get_stock({product_id}) "
            f"| Actual attempt: {attempt}"
        )

        # A001は最初の2回だけ一時障害、3回目に復旧。
        if product_id == "A001":
            if attempt <= 2:
                raise StockServiceTimeout("Simulated transient failure.")

            return {
                "success": True,
                "product_id": product_id,
                "quantity": 12,
            }

        # B002は今回の実験中は復旧しない一時障害。
        if product_id == "B002":
            raise StockServiceTimeout("Simulated persistent timeout.")

        # 商品不存在は再試行対象外。
        raise ProductNotFoundError("Product does not exist.")

    return get_stock, attempts


class RetryMiddleware(FunctionMiddleware):
    """読み取り専用Toolに対する独自Retryポリシー。"""

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay: float = 1.0,
    ) -> None:

        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

        if base_delay < 0:
            raise ValueError("base_delay must be >= 0")

        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.logical_calls = 0
        self.retries = 0

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        self.logical_calls += 1
        call_id = context.metadata.get("call_id")

        print(f"[MW] Logical call: {self.logical_calls}")
        print(f"[MW] Tool: {context.function.name}")
        print(f"[MW] Call ID: {call_id}")

        # 今回は登録済みの読み取り専用 get_stock だけを対象とする。
        # 実システムでは Tool 名だけではなく、信頼された実装・権限・
        # 冪等性などを確認して対象を明示的に限定する。
        if context.function.name != "get_stock":
            await call_next()
            return

        for attempt in range(1, self.max_attempts + 1):

            print(f"[MW] Attempt {attempt}/{self.max_attempts}")

            try:
                # Core 1.26.0 では下流処理を再実行できる。
                # 前回の失敗時の result を残さない。
                context.result = None
                await call_next()

            except StockServiceTimeout:

                # この実験で一時障害と定義した例外だけを再試行する。
                context.result = None

                if attempt == self.max_attempts:
                    print("[MW] RETRY LIMIT REACHED")

                    # Framework の通常の Tool エラー処理へ伝播させる。
                    raise

                delay = self.base_delay * ( 2 ** (attempt - 1))

                print(f"[MW] TRANSIENT ERROR -> wait {delay:.1f}s")

                # 非同期の待機。イベントループをブロックしない。
                # キャンセルは握りつぶさず呼び出し元へ伝播させる。
                await asyncio.sleep(delay)

                self.retries += 1

            except ProductNotFoundError:

                context.result = None

                print("[MW] NON-RETRYABLE ERROR")

                raise

            else:
                print(f"[MW] SUCCESS on attempt {attempt}")
                return

        # 他の例外、認可エラー、MiddlewareFailure 等は捕捉しない。


async def run_case(
    chat_client: OpenAIChatClient,
    title: str,
    product_id: str,
    max_attempts: int,
) -> None:

    get_stock, attempts = create_stock_tool()

    retry_middleware = RetryMiddleware(
        max_attempts=max_attempts,
        base_delay=1.0,
    )

    agent = Agent(
        client=chat_client,
        name="StockAgent",
        instructions=(
            "あなたは在庫確認 Agent です。"
            "指定された商品 ID の在庫を get_stock で1回確認してください。"
            "Tool Call を複数生成したり、Tool の失敗後に再度呼び出したりしないでください。"
            "再試行はアプリケーション側の Middleware に任せてください。"
            "取得できなかった場合は不明と回答し、推測しないでください。"
            "日本語で簡潔に回答してください。"
        ),
        tools=[get_stock],
        middleware=[retry_middleware],
        default_options={"store": False},
    )

    session = agent.create_session()

    question = f"商品 {product_id} の在庫数を get_stock で確認してください。"

    print("\n" + "=" * 60)
    print(f"Case: {title}")
    print(f"Max attempts per logical call: {max_attempts}")
    print(f"User: {question}")

    started_at = perf_counter()

    result = await agent.run(
        question,
        session=session,
    )

    elapsed = perf_counter() - started_at

    print("\n=== Final Agent Response ===")
    print(result.text)

    print("\n=== Execution Summary ===")
    print(f"Logical Tool Calls: {retry_middleware.logical_calls}")
    print(f"Actual Tool Executions: {sum(attempts.values())}")
    print(f"Middleware Retries: {retry_middleware.retries}")
    print(f"Actual Attempts by Product: {attempts}")
    print(f"Total Agent Run Duration: {elapsed:.2f} seconds")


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

        # LLM 側の追加 Tool Call を抑えるためのソフト上限。
        # 同じ Tool Call 内で Middleware が再実行する回数の上限ではない。
        # 1回のモデル応答に複数 Tool Call があれば超える場合がある。
        chat_client.function_invocation_configuration["max_function_calls"] = 1

        cases = [
            ("1: Baseline (no retry)", "A001", 1),
            ("2: Transient failure (recovery)", "A001", 3),
            ("3: Transient failure (retry exhausted)", "B002", 3),
            ("4: Permanent failure (no retry)", "X999", 3),
        ]

        for title, product_id, max_attempts in cases:
            await run_case(
                chat_client,
                title,
                product_id,
                max_attempts,
            )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())