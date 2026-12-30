import asyncio
import os

from typing import Literal
from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel

from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient


class Classification(BaseModel):
    # 分類結果を固定の選択肢に制限する。
    category: Literal["password", "pc_replacement", "other"]


async def main():
    async with AsyncOpenAI(
        # 今回は共通して GPT-6.1-sol を使用しているが、本番実装時には Decisions 系モデルを使うことも検討する。
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        classifier = Agent(
            client=chat_client,
            name="ClassifierAgent",
            instructions="""
                Classify the user's IT support inquiry into exactly one category:

                - password: Password policy, changes, or resets.
                - pc_replacement: Company PC replacement.
                - other: Anything outside these categories or unclear.

                Do not answer the inquiry or execute any action.
            """,
            default_options={"store": False},
        )

        test_cases = [
            (
                "社内パスワードは何日ごとに変更が必要ですか？",
                "password",
            ),
            (
                "会社のPCを交換するにはどうすればよいですか？",
                "pc_replacement",
            ),
            (
                "経費精算の締め日はいつですか？",
                "other",
            ),
        ]

        # 各問い合わせを独立した Session で順番に処理する。
        for question, expected in test_cases:

            session = classifier.create_session()

            # Structured Output で分類結果を取得する。
            response = await classifier.run(
                question,
                session=session,
                options={"response_format": Classification},
            )

            result = response.value

            # 処理分岐は LLM ではなくアプリケーションが決定する。
            category = (
                result.category
                if isinstance(result, Classification)
                else None
            )

            next_step = (
                "KNOWLEDGE_SEARCH"
                if category in ("password", "pc_replacement")
                else "MANUAL_REVIEW"
            )

            print("\n=== Inquiry ===")
            print(question)
            print("Session ID:", session.session_id)
            print("Category:", category)
            print("Next Step:", next_step)
            print(
                "[CHECK]",
                "PASS" if category == expected else "FAIL",
            )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())