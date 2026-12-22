import asyncio
import os
from collections.abc import Awaitable, Callable

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    ChatResponse,
    Content,
    Message,
    MiddlewareTermination,
)
from agent_framework.openai import OpenAIChatClient


class HttpRequestCounter:
    """OpenAI SDK が送信する HTTP リクエストを観測する。"""

    def __init__(self) -> None:
        self.count = 0

    async def on_request(self, request: httpx.Request) -> None:
        self.count += 1

        # ヘッダーや API キー、リクエスト本文は表示しない。
        print(f"[HTTP REQUEST #{self.count}] {request.method}")


class InputEnrichmentMiddleware(ChatMiddleware):
    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        print("[INPUT MW] Adding application-provided product information")

        # 元のリストを直接変更せず、今回の呼び出し用に組み立てる。
        # 以下は実験用の架空の商品マスター情報。
        context.messages = [
            *context.messages,
            Message(
                role="system",
                contents=[
                    "アプリケーションが提供するデモ商品情報："
                    "商品ID A001、商品名 ノートPC、価格150,000円、"
                    "在庫12台。"
                ],
            ),
        ]

        # 元の設定を維持したまま、この呼び出しの指示を追加する。
        options = dict(context.options or {})

        original_instructions = options.get("instructions") or ""

        options["instructions"] = (
            f"{original_instructions}\n"
            "回答の最初の行を「商品情報」としてください。"
        )

        context.options = options

        print("[INPUT MW] Instructions updated")

        await call_next()


class OutputNoticeMiddleware(ChatMiddleware):
    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        await call_next()

        if not isinstance(context.result, ChatResponse):
            return

        response = context.result

        # この実験は Tool なし・非ストリーミング・非構造化出力を対象とする。
        # Tool Call やその他の制御用 Content を書き換えない。
        if any(
            content.type == "function_call"
            for message in response.messages
            for content in message.contents
        ):
            return

        for message in reversed(response.messages):
            if message.role == "assistant" and message.text:

                # 応答 ID や Usage Details などを維持し、
                # テキストだけを追加する。
                message.contents.append(
                    Content.from_text(
                        "\n\n[APP NOTICE] この表示はアプリケーションが追加しました。"
                    )
                )

                print("[OUTPUT MW] Notice appended to assistant response")
                break


class RequestBlockMiddleware(ChatMiddleware):
    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        # 実験用に、この Middleware を登録したケースは常にブロックする。
        # 本番の認可判定を再現するコードではない。
        print("[BLOCK MW] Model invocation denied by application policy")

        context.result = ChatResponse(
            messages=[
                Message(
                    role="assistant",
                    contents=[
                        "このリクエストはアプリケーションの"
                        "実験用ポリシーによってブロックされました。"
                    ],
                )
            ],
            finish_reason="stop",
        )

        # 下流 Middleware やモデルを呼び出さずに結果を返す。
        raise MiddlewareTermination(result=context.result)


class ModelLoggingMiddleware(ChatMiddleware):
    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        print("\n[MODEL INPUT]")

        options = context.options or {}

        print(f"Store: {options.get('store')}")
        print(f"Instructions: {options.get('instructions')}")

        for message in context.messages:
            print(f"[{message.role}] {message.text}")

        await call_next()

        print("\n[MODEL OUTPUT - BEFORE TRANSFORMATION]")

        if isinstance(context.result, ChatResponse):
            print(context.result.text)
            print(f"Response ID: {context.result.response_id}")


async def run_case(
    chat_client: OpenAIChatClient,
    http_counter: HttpRequestCounter,
    *,
    case: str,
) -> None:
    print("\n" + "=" * 60)
    print(f"Case: {case}")

    logger = ModelLoggingMiddleware()

    if case == "baseline":
        middleware = [logger]

    elif case == "transform":
        # 入力変更後に Logger が動作し、
        # モデル応答の観測後に出力を変更する。
        middleware = [
            InputEnrichmentMiddleware(),
            OutputNoticeMiddleware(),
            logger,
        ]

    elif case == "blocked":
        # Block Middleware より内側の Logger とモデルは実行されない。
        middleware = [
            RequestBlockMiddleware(),
            logger,
        ]

    else:
        raise ValueError(f"Unknown case: {case}")

    agent = Agent(
        client=chat_client,
        name="ProductInformationAgent",
        instructions=(
            "あなたは商品情報を案内するAgentです。"
            "日本語で簡潔に回答してください。"
            "提供された商品情報だけを使用し、"
            "情報が不足している場合は不明と回答してください。"
        ),
        middleware=middleware,
        default_options={"store": False},
    )

    session = agent.create_session()

    user_input = (
        "商品A001の商品名、価格、在庫数を教えてください。"
    )

    print(f"User: {user_input}")

    before = http_counter.count

    result = await agent.run(
        user_input,
        session=session,
    )

    print("\n=== Final Agent Response ===")
    print(result.text)

    http_requests = http_counter.count - before

    print("\n=== Execution Summary ===")
    print("Application Agent Runs: 1")
    print(f"HTTP Requests: {http_requests}")

    if case == "blocked":
        print(f"Model Request Suppressed: {http_requests == 0}")


async def main() -> None:
    http_counter = HttpRequestCounter()

    # HTTPX で実際の SDK によるリクエスト試行回数も観測する。
    async with httpx.AsyncClient(
        event_hooks={
            "request": [http_counter.on_request],
        },
    ) as http_client:

        # OpenAI SDKでAzure OpenAI v1 APIへ接続する。
        async with AsyncOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
            http_client=http_client,
        ) as openai_client:

            chat_client = OpenAIChatClient(
                model="gpt-6.1-sol",
                async_client=openai_client,
            )

            for case in ("baseline", "transform", "blocked"):
                await run_case(
                    chat_client,
                    http_counter,
                    case=case,
                )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())