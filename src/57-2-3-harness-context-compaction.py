import asyncio
import os

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    AgentSession,
    InMemoryHistoryProvider,
    SlidingWindowStrategy,
    create_harness_agent,
    included_messages,
)
from agent_framework.openai import OpenAIChatClient


REFERENCE = "DEMO-REF-7Q2K"

# 実験で Compaction を発生させるためのダミー文字列（約7,000文字）。
PADDING = "sample " * 1000

QUESTIONS = [
    f"参照コードは {REFERENCE} です。次はダミーデータです。\n"
    f"{PADDING}\n受領したらコードを復唱せず、ACKとだけ回答してください。",
    f"追加のダミーデータです。\n{PADDING}\nACKとだけ回答してください。",
    "最初に伝えた参照コードを回答してください。分からなければUNKNOWNと回答してください。",
]


def show_history(session: AgentSession) -> None:
    # 保存された全履歴と、Compaction で除外されていない履歴を比較する。
    stored = session.state.get("in_memory", {}).get("messages", [])
    included = included_messages(stored)

    print("Stored Messages:", len(stored))
    print("Included Messages:", len(included))
    print("Excluded Messages:", len(stored) - len(included))
    print("Reference in stored history:", any(REFERENCE in m.text for m in stored))
    print("Reference in included history:", any(REFERENCE in m.text for m in included))


async def main() -> None:
    reference_seen: list[bool] = []

    async def observe_request(request: httpx.Request) -> None:
        # HTTP リクエスト本文全体やヘッダーは表示せず、参照コードの有無だけ確認する。
        if request.method == "POST":
            present = REFERENCE.encode() in request.content
            reference_seen.append(present)
            print("[MODEL REQUEST] Reference present:", present)

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        http_client=httpx.AsyncClient(event_hooks={"request": [observe_request]}),
    ) as openai_client:
        client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # 同じ Harness 構成で Compaction の設定だけを変更する。
        cases = [
            ("1: Disabled", {"disable_compaction": True}, True),
            ("2: Default token budget", {}, False),
            (
                "3: Sliding window",
                {
                    "before_compaction_strategy": SlidingWindowStrategy(
                        keep_last_groups=2
                    ),
                    "after_compaction_strategy": SlidingWindowStrategy(
                        keep_last_groups=2
                    ),
                },
                False,
            ),
        ]

        for title, config, expected_reference in cases:
            print(f"\n=== {title} ===")

            agent = create_harness_agent(
                client=client,
                name="CompactionAgent",

                # 今回は会話履歴だけを比較するため、他の機能は無効にする。
                disable_todo=True,
                disable_mode=True,
                disable_file_memory=True,
                disable_web_search=True,

                harness_instructions="",
                agent_instructions="Follow the user's instructions. Do not guess missing information.",
                history_provider=InMemoryHistoryProvider(skip_excluded=True),
                default_options={"store": False},

                # 実モデルの上限ではなく、実験用の小さな Compaction 予算。
                max_context_window_tokens=4096,
                max_output_tokens=512,

                **config,
            )

            session = agent.create_session()
            print("Context Providers:", [type(p).__name__ for p in agent.context_providers])
            strategy = agent.compaction_strategy
            print("Before-call Strategy:", type(strategy).__name__ if strategy else None)

            for number, question in enumerate(QUESTIONS, start=1):
                print(f"\n--- Turn {number} ---")
                print("User input length:", len(question))
                reference_seen.clear()

                response = await agent.run(question, session=session)
                print("Answer:", response.text)
                show_history(session)

            # LLM の回答だけではなく、最後のリクエストに参照コードが含まれたかを判定する。
            passed = bool(reference_seen) and all(
                seen == expected_reference for seen in reference_seen
            )
            
            print("Expected reference in final model request:", expected_reference)
            print("[CHECK]", "PASS" if passed else "FAIL")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
