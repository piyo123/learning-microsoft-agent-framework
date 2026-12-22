import asyncio
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentContext,
    AgentLoopMiddleware,
    AgentMiddleware,
    AgentResponse,
)
from agent_framework.openai import OpenAIChatClient


class IterationLoggingMiddleware(AgentMiddleware):
    """AgentLoopMiddlewareの内側で、各反復を観測する。"""

    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        print(f"\n[ITERATION #{self.count}] START")

        await call_next()

        print(f"[ITERATION #{self.count}] END")

        if isinstance(context.result, AgentResponse):
            print(context.result.text)


async def run_case(
    chat_client: OpenAIChatClient,
    *,
    stop_by_predicate: bool,
) -> None:
    logger = IterationLoggingMiddleware()
    predicate_calls = 0

    print("\n" + "=" * 60)
    print(f"Stop by predicate: {stop_by_predicate}")

    def should_continue(
        *,
        iteration: int,
        last_result: AgentResponse,
        **kwargs,
    ) -> bool:
        nonlocal predicate_calls
        predicate_calls += 1

        # Case A: 2回目の反復後に停止する。
        # Case B: 常に継続を要求し、上限による停止を観測する。
        keep_going = iteration < 2 if stop_by_predicate else True

        print(
            f"[PREDICATE] iteration={iteration}, "
            f"response_length={len(last_result.text)}, "
            f"continue={keep_going}"
        )
        return keep_going

    def next_message(*, iteration: int, **kwargs) -> str:
        message = (
            "これまでの商品情報を維持したまま、"
            "直前の説明文をさらに簡潔に改善してください。"
        )
        print(f"[NEXT MESSAGE] after iteration={iteration}: {message}")
        return message

    loop = AgentLoopMiddleware(
        should_continue,
        max_iterations=3,
        next_message=next_message,
        # 同じ Session で会話履歴を引き継ぐ。
        # 今回は追加の進捗ログ注入を無効化する。
        inject_progress=False,
        # 非ストリーミング実行では最後の反復結果だけを返す。
        return_final_only=True,
    )

    agent = Agent(
        client=chat_client,
        name="ProductWriterAgent",
        instructions=(
            "あなたは商品説明文を作成するエージェントです。"
            "与えられた商品情報だけを使用し、日本語で回答してください。"
            "改善指示を受けた場合も元の商品情報を保持してください。"
        ),

        # 順番大切。
        # 例えば logger を先に登録すると、Loggerはループ全体を包むことになるため
        # 個々の反復ではなく、ループ全体の開始と終了を観測する構成になる。
        middleware=[ 
            loop,
            logger,
        ],

        default_options={"store": False},
    )

    session = agent.create_session()

    task = (
        "次の商品情報から、顧客向けの説明文を作成してください。\n"
        "商品ID: A001\n"
        "商品名: ノートPC\n"
        "在庫数: 12台\n"
        "価格: 150,000円"
    )

    # アプリケーション側の agent.run() は1回だけ。
    # 内部の反復は AgentLoopMiddleware が制御する。
    print("\n[APPLICATION] agent.run() START")
    result = await agent.run(task, session=session)
    print("\n[APPLICATION] agent.run() END")

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Loop Summary ===")
    print("Application Agent Runs: 1")
    print(f"Agent Iterations: {logger.count}")
    print(f"Predicate Calls: {predicate_calls}")
    print(f"Max Iterations: {loop.max_iterations}")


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

        await run_case(chat_client, stop_by_predicate=True)
        await run_case(chat_client, stop_by_predicate=False)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())