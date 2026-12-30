import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    Content,
    FunctionInvocationContext,
    FunctionMiddleware,
    SkillsProvider,
    ToolApprovalMiddleware,
)
from agent_framework.openai import OpenAIChatClient


SKILL_NAME = "purchase-policy-report"
SKILL_DIR = Path(__file__).resolve().parent / "skills" / SKILL_NAME
RESOURCE_NAME = "references/purchase-policy.md"

# 観測用のマーカー。これらを Agent の Instructions には入れない。
SKILL_BODY_MARKER = "【購入規定レポート】"
RESOURCE_BODY_MARKER = "PUR-2026-07"

PRODUCT_DATA = (
    "商品ID: A001\n"
    "商品名: ノートPC\n"
    "在庫数: 12台\n"
    "税込単価: 150,000円\n"
    "希望購入数: 10台\n"
)


class ChatLoggingMiddleware(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0
        self.observations: list[tuple[bool, bool, bool]] = []

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        options = context.options or {}
        instructions = options.get("instructions") or ""

        print(f"\n[CHAT #{self.count}] MODEL INPUT")
        print(f"Instructions:\n{instructions}")
        print("Tools:", [
            getattr(tool, "name", type(tool).__name__)
            for tool in (options.get("tools") or [])
        ])

        model_input = [str(instructions)]

        for message in context.messages:
            for content in message.contents:
                if content.type == "text":
                    value = content.text or ""
                    print(f"[{message.role}] {value}")
                elif content.type == "function_call":
                    value = str(content.arguments)
                    print(f"[function_call] {content.name}: {value}")
                elif content.type == "function_result":
                    value = str(content.result)
                    print(f"[function_result] {value}")
                else:
                    continue

                model_input.append(value)

        # Framework 内部のモデル入力を観測する。HTTP の生 JSON ではない。
        combined = "\n".join(model_input)
        observation = (
            SKILL_NAME in combined,
            SKILL_BODY_MARKER in combined,
            RESOURCE_BODY_MARKER in combined,
        )
        self.observations.append(observation)

        print(f"[OBSERVATION] Skill name present: {observation[0]}")
        print(f"[OBSERVATION] Skill body present: {observation[1]}")
        print(f"[OBSERVATION] Resource body present: {observation[2]}")

        await call_next()


class SkillToolLoggingMiddleware(FunctionMiddleware):

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        name = context.function.name
        self.calls.append(name)

        print(f"\n[TOOL START] {name}")
        print(f"Arguments: {context.arguments}")

        await call_next()

        print(f"[TOOL END] {name}")


def allow_resource(skill_name: str, relative_path: str) -> bool:
    # Skill の検索時に、対象とするResourceを限定する。
    allowed = (
        skill_name == SKILL_NAME
        and relative_path == RESOURCE_NAME
    )
    print(f"[RESOURCE FILTER] {skill_name}/{relative_path}: {allowed}")
    return allowed


def approve_read_only_skill_call(function_call: Content) -> bool:
    # 自動承認の対象を、固定のローカル Skill と Resource に限定する。
    # script 実行や、この名前に一致しない操作は自動承認しない。
    if function_call.type != "function_call" or function_call.hosted:
        return False

    arguments = function_call.parse_arguments()

    if not isinstance(arguments, dict):
        return False

    if function_call.name == "load_skill":
        approved = arguments == {"skill_name": SKILL_NAME}

    elif function_call.name == "read_skill_resource":
        approved = arguments == {
            "skill_name": SKILL_NAME,
            "resource_name": RESOURCE_NAME,
        }

    else:
        return False

    if approved:
        print(f"[AUTO APPROVAL] {function_call.name}: {arguments}")

    return approved


async def run_case(
    chat_client: OpenAIChatClient,
    title: str,
    question: str,
    *,
    expect_resource: bool,
) -> None:
    
    print("\n" + "=" * 60)
    print(f"Case: {title}")

    provider = SkillsProvider.from_paths(
        skill_paths=SKILL_DIR,
        resource_extensions=(".md",),
        search_depth=2,
        resource_filter=allow_resource,
        script_extensions=(),
        script_runner=None,
    )

    chat_logger = ChatLoggingMiddleware()
    tool_logger = SkillToolLoggingMiddleware()
    approval_middleware = ToolApprovalMiddleware(
        auto_approval_rules=[approve_read_only_skill_call],
    )

    agent = Agent(
        client=chat_client,
        name="PurchasePolicyAgent",
        instructions=(
            "あなたは顧客向けの商品購入案内を行うAgentです。"
            "依頼に適したSkillをload_skillで読み込んでから作業してください。"
            "Skill本文で必要とされる場合に限り、そのResourceを"
            "read_skill_resourceで読み込んでください。"
            "情報を推測せず、確認した内容に基づいて日本語で回答してください。"
            "スクリプト実行や外部システムの操作は行わないでください。"
        ),
        context_providers=[provider],
        middleware=[
            approval_middleware,
            chat_logger,
            tool_logger,
        ],
        default_options={"store": False},
    )

    # Case 間で履歴を共有しない。
    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"User: {question}")

    result = await agent.run(question, session=session)

    if result.user_input_requests:
        print("[STATUS] Unexpected pending approval. Stopped.")
        return

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Progressive Disclosure Summary ===")
    for index, (metadata, skill_body, resource_body) in enumerate(
        chat_logger.observations, start=1
    ):
        print(
            f"Chat #{index}: metadata={metadata}, "
            f"skill_body={skill_body}, resource_body={resource_body}"
        )

    expected_calls = (
        ["load_skill", "read_skill_resource"]
        if expect_resource else ["load_skill"]
    )
    expected_observations = [
        (True, False, False),
        (True, True, False),
    ]
    if expect_resource:
        expected_observations.append((True, True, True))

    print("\n=== Execution Summary ===")
    print(f"Chat Calls: {chat_logger.count}")
    print(f"Tool Calls: {tool_logger.calls}")
    print(f"Expected Tool Calls: {expected_calls}")
    print(f"Resource Expected: {expect_resource}")
    print(f"Policy ID included in answer: {RESOURCE_BODY_MARKER in result.text}")

    # これは情報開示の動作検証であり、レポートの全内容や
    # 計算の正確性を自動評価するものではない。
    passed = (
        tool_logger.calls == expected_calls
        and chat_logger.observations == expected_observations
        and SKILL_BODY_MARKER in result.text
        and (RESOURCE_BODY_MARKER in result.text) == expect_resource
    )
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")


async def main() -> None:
    for path in (SKILL_DIR / "SKILL.md", SKILL_DIR / RESOURCE_NAME):
        if not path.is_file():
            raise FileNotFoundError(f"Required file not found: {path}")
        print(f"File: {path}")

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        await run_case(
            chat_client,
            "1: Basic report (resource not needed)",
            PRODUCT_DATA + "割引前の税込合計と在庫上の購入可否だけを確認してください。\n"
            "割引は適用しないでください。",
            expect_resource=False,
        )

        await run_case(
            chat_client,
            "2: Apply purchase policy (resource needed)",
            PRODUCT_DATA + "数量割引規定を確認して適用し、割引前後の金額、"
            "割引率、割引額、規定IDと在庫上の購入可否を報告してください。",
            expect_resource=True,
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
