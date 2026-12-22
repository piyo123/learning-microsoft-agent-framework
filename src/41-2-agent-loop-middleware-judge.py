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
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self,
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        print(f"\n[WRITER #{self.count}] START")

        # 2回目以降は Framework が生成した改善指示を観測する。
        if self.count > 1:
            print("[WRITER INPUT]")
            for message in context.messages:
                print(message.text)

        await call_next()

        print(f"[WRITER #{self.count}] END")

        if isinstance(context.result, AgentResponse):
            print(context.result.text)


class LoggingJudgeClient:
    """評価用Chat Clientを包み、評価結果を観測する。"""

    def __init__(self, client: OpenAIChatClient) -> None:
        self.client = client
        self.count = 0
        self.last_answered: bool | None = None

    async def get_response(self, messages, *, options=None, **kwargs):
        self.count += 1
        print(f"\n[JUDGE #{self.count}] START")

        # Framework が指定した response_format などを維持する。
        judge_options = dict(options or {})
        judge_options["store"] = False

        response = await self.client.get_response(
            messages,
            options=judge_options,
            **kwargs,
        )

        # 判定内容をログに残すだけで、評価結果は変更しない。
        verdict = response.value

        self.last_answered = getattr(verdict, "answered", None)

        print(f"[JUDGE #{self.count}] answered={self.last_answered}")

        if self.last_answered is not None:
            print(f"[JUDGE FEEDBACK] {verdict.reasoning}")
        else:
            print("[JUDGE RAW RESPONSE]")
            print(response.text)

        print(f"[JUDGE #{self.count}] END")

        return response


async def main() -> None:
    # OpenAI SDKでAzure OpenAI v1 APIへ接続する。
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        # 同じモデルを使用しても、Writer と Judge は別の役割を持つ。
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        judge_chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        judge = LoggingJudgeClient(judge_chat_client)
        logger = IterationLoggingMiddleware()

        loop = AgentLoopMiddleware.with_judge(
            judge,
            criteria=[
                "商品名、商品ID、価格、在庫数を正確に含めること。",
                "与えられていない仕様や性能を追加しないこと。",
                "顧客向けの簡潔で読みやすい日本語であること。",
            ],
            # {{criteria}} は Framework が上記の評価基準に置き換える。
            # 最後の独立行という追加基準は Judge のみに与え、
            # 評価による改善が起こる様子を観測しやすくする。
            instructions=(
                "あなたは商品説明文の評価者です。"
                "元の依頼と直前の回答を比較し、すべての基準を評価してください。"
                "さらに、説明文の末尾に「商品ID：A001」という独立した行を"
                "正確に含めることを必須とします。"
                "全条件を満たす場合だけ answered=true とし、"
                "不足があれば answered=false としてください。"
                "reasoning には判定の理由と、必要な改善点を日本語で記述してください。"
                "構造化出力が使えない場合は末尾の独立行に"
                "VERDICT: DONE または VERDICT: MORE を記述してください。"
                "{{criteria}}"
            ),
            max_iterations=3,
        )

        # with_judge() は return_final_only を引数に持たないため、
        # 生成された Middleware の設定を変更する。
        loop.return_final_only = True

        agent = Agent(
            client=chat_client,
            name="ProductWriterAgent",
            instructions=(
                "あなたは顧客向け商品説明文を作成するAgentです。"
                "与えられた情報だけを使い、日本語で回答してください。"
                "評価者から改善指示を受けた場合は、不足を修正してください。"
            ),
            middleware=[loop, logger],
            default_options={"store": False},
        )

        session = agent.create_session()

        task = (
            "以下の商品情報から、顧客向けの説明文を作成してください。\n"
            "商品ID: A001\n"
            "商品名: ノートPC\n"
            "在庫数: 12台\n"
            "価格: 150,000円\n"
            "簡潔で分かりやすい文章にしてください。"
        )

        print("=== User Task ===")
        print(task)
        print("\n[APPLICATION] agent.run() START")

        result = await agent.run(task, session=session)

        print("\n[APPLICATION] agent.run() END")

        print("\n=== Final Response ===")
        print(result.text)

        print("\n=== Loop Summary ===")
        print("Application Agent Runs: 1")
        print(f"Writer Iterations: {logger.count}")
        print(f"Judge Calls: {judge.count}")
        print(f"Max Iterations: {loop.max_iterations}")
        print(f"Last Structured Verdict: {judge.last_answered}")

        # 上限到達時は最後の Writer 応答が評価されない場合がある。
        if judge.count < logger.count:
            print("[STATUS] 最後の Writer 応答は Judge による評価を受けていません。")
        elif judge.last_answered is True:
            print("[STATUS] Judge が完了と判定しました。")
        else:
            print("[STATUS] 構造化された完了判定は確認できませんでした。")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())