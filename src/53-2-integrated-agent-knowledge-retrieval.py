import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel

from agent_framework import Agent, MCPStdioTool
from agent_framework.openai import OpenAIChatClient


# 分類結果を固定の選択肢に制限する。
class Classification(BaseModel):
    category: Literal["password", "pc_replacement", "other"]


async def main():
    server_path = Path(__file__).with_name(
        "53-2-knowledge-mcp-server.py"
    ).resolve()

    async with (
        AsyncOpenAI(
            # 今回は共通して GPT-6.1-sol を使用しているが、本番実装時には Decisions 系モデルを使うことも検討する。
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        ) as openai_client,

        # 現在の Python 環境で MCP Server を子プロセスとして起動する。
        MCPStdioTool(
            name="ITKnowledge",
            command=sys.executable,
            args=[str(server_path)],
            load_prompts=False,
        ) as knowledge,
    ):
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
            ("社内パスワードは何日ごとに変更が必要ですか？", "password", "FAQ-001"),
            ("会社のPCを交換するにはどうすればよいですか？", "pc_replacement", "FAQ-003"),
            ("経費精算の締め日はいつですか？", "other", None),
        ]

        for question, expected_category, expected_id in test_cases:
            response = await classifier.run(
                question,
                session=classifier.create_session(),
                options={"response_format": Classification},
            )

            result = response.value
            category = (
                result.category
                if isinstance(result, Classification)
                else None
            )

            print("\n=== Inquiry ===")
            print(question)
            print("Category:", category)

            documents = []

            # アプリケーションが検索の要否を決め、
            # MCP Tool を直接呼び出す。
            if category in ("password", "pc_replacement"):
                print("[MCP CALL]", "search_knowledge", category)

                contents = await knowledge.call_tool(
                    "search_knowledge",
                    category=category,
                )

                # MAF の Content から MCP Server の JSON 結果を取り出す。
                documents = json.loads(contents[0].text)["documents"]

                print(json.dumps(
                    documents,
                    ensure_ascii=False,
                    indent=2,
                ))

            next_step = (
                "ANSWER_GENERATION"
                if documents
                else "MANUAL_REVIEW"
            )

            print("Next Step:", next_step)

            # 分類と検索された FAQ ID を確認する。
            expected_ids = [expected_id] if expected_id else []

            passed = (
                category == expected_category
                and [doc["id"] for doc in documents] == expected_ids
            )

            print("[CHECK]", "PASS" if passed else "FAIL")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())