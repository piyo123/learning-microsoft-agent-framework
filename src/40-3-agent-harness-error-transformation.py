import asyncio
import json
import os
from collections.abc import Awaitable, Callable

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI
from agent_framework import (
    Agent,
    FunctionInvocationContext,
    FunctionMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# Learning data only
STOCK = {"A001": 12}


class ProductNotFoundError(Exception):
    """The requested product does not exist."""


class StockServiceTimeout(TimeoutError):
    """The inventory service timed out."""


# ============================================================
# Error Transformation Middleware
# ============================================================

class ErrorTransformationMiddleware(FunctionMiddleware):

    def __init__(self):
        self.transformed_count = 0

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        try:
            await call_next()

        # 想定される業務・サービス例外だけを変換する。
        # MiddlewareFailure やキャンセル、
        # 未知の例外はここで握りつぶさない。

        except ProductNotFoundError as exc:
            self.transform(
                context,
                exc,
                error_code="PRODUCT_NOT_FOUND",
                message="The requested product does not exist.",
                retryable=False,
            )

        except StockServiceTimeout as exc:
            self.transform(
                context,
                exc,
                error_code="STOCK_SERVICE_TIMEOUT",
                message=(
                    "The inventory service is temporarily unavailable."
                ),
                retryable=True,
            )

    def transform(
        self,
        context: FunctionInvocationContext,
        exc: Exception,
        *,
        error_code: str,
        message: str,
        retryable: bool,
    ) -> None:

        self.transformed_count += 1

        # 内部向け診断情報。
        # 例外の生メッセージや秘密情報は記録しない。
        print(
            f"[INTERNAL ERROR] tool={context.function.name} "
            f"type={type(exc).__name__}"
        )

        # LLM へ返す情報は、
        # 許可した定型メッセージだけで構成する。
        #
        # retryable=Trueは再試行候補という情報であり、
        # 自動再試行は行わない。
        error = {
            "success": False,
            "error_code": error_code,
            "message": message,
            "retryable": retryable,
        }

        # Tool を実行済みのため、ここでは再実行しない。
        # 例外を代替 Tool 結果に変換し、
        # Agent Loop を継続させる。
        context.result = json.dumps(
            error,
            ensure_ascii=False,
        )

        print(f"[TRANSFORMED] {context.result}")


# ============================================================
# Model Request Observation
# ============================================================

async def log_model_request(
    request: httpx.Request,
) -> None:

    # 学習用の Responses API リクエストだけを観測する。
    # ヘッダー、APIキー、指示文、ユーザー入力は表示しない。
    if (
        request.method != "POST"
        or not request.url.path.rstrip("/").endswith("/responses")
    ):
        return

    body = json.loads(request.content)
    items = body.get("input", [])

    if not isinstance(items, list):
        return

    for item in items:

        if (
            isinstance(item, dict)
            and item.get("type") == "function_call_output"
        ):
            output = item.get("output")

            if not isinstance(output, str):
                output = json.dumps(
                    output,
                    ensure_ascii=False,
                )

            print(
                f"[MODEL INPUT] call_id={item.get('call_id')} "
                f"output={output}"
            )


# ============================================================
# Create Agent
# ============================================================

def create_agent(
    chat_client: OpenAIChatClient,
    use_middleware: bool,
) -> tuple[Agent, ErrorTransformationMiddleware | None]:

    @tool
    def get_stock(product_id: str) -> dict:
        """Get the current stock for a product ID."""

        print(f"[TOOL] get_stock({product_id})")

        if product_id == "A002":

            # 内部情報を含む例外を模擬する。
            # 実際の秘密情報は使用しない。
            raise StockServiceTimeout(
                "DEMO_INTERNAL_DETAIL: "
                "inventory-backend connection timeout"
            )

        if product_id not in STOCK:

            raise ProductNotFoundError(
                "DEMO_INTERNAL_DETAIL: "
                f"product lookup failed for {product_id}"
            )

        return {
            "success": True,
            "product_id": product_id,
            "quantity": STOCK[product_id],
        }

    middleware = (
        ErrorTransformationMiddleware()
        if use_middleware
        else None
    )

    agent = Agent(
        client=chat_client,
        name="StockAgent",
        instructions=(
            "Use get_stock for each requested product ID exactly once. "
            "For this experiment, do not retry any failed tool calls, even if retryable is true. "
            "Report valid results and actual error codes or error messages received from tools in Japanese. "
            "Do not guess missing stock or infer an error cause that was not provided by the tool result."
        ),
        tools=[get_stock],
        middleware=(
            [middleware]
            if middleware is not None
            else []
        ),
        # Azure OpenAI サービス側の応答チェーンに依存せず、
        # ローカルで管理する会話履歴を使用する。
        default_options={"store": False},
    )

    return agent, middleware


# ============================================================
# Main
# ============================================================

async def main():

    # HTTPX のリクエストフックを使用し、
    # 実際の Tool 結果を観測する。

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        http_client=httpx.AsyncClient(
            event_hooks={
                "request": [log_model_request],
            },
        ),
    ) as openai_client:

        # OpenAI SDK のクライアントを Agent Framework へ渡す。
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # 生の例外の詳細を LLM に返さない。
        # Middleware なしの場合は、
        # Framework の通常のエラー処理を観測する。
        chat_client.function_invocation_configuration[
            "include_detailed_errors"
        ] = False

        task = (
            "商品A001、A002、X999の在庫数を、"
            "get_stockを使用してそれぞれ1回ずつ確認してください。"
            "失敗した場合は、取得結果に含まれるエラーの情報を示してください。"
            "再試行はせず、結果を表にまとめてください。"
        )

        # 同じ Tool と同じ質問で、
        # Middleware の有無だけを比較する。

        for use_middleware in [False, True]:

            print("\n" + "=" * 60)
            print(
                f"Error Transformation Middleware: {use_middleware}"
            )
            print(f"User: {task}")

            agent, middleware = create_agent(
                chat_client=chat_client,
                use_middleware=use_middleware,
            )

            result = await agent.run(task)

            print("\n=== Final Response ===")
            print(result.text)

            if middleware is not None:
                print("\n=== Error Transformation Summary ===")
                print(
                    f"Transformed Errors: "
                    f"{middleware.transformed_count}"
                )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())