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


SKILL_DIR = Path(__file__).resolve().parent / "skills" / "purchase-report"
SKILL_NAME = "purchase-report"
BODY_MARKER = "【購入確認レポート】"

TASK = (
    "次の商品情報から顧客向けの購入確認レポートを作成してください。\n"
    "商品ID: A001\n"
    "商品名: ノートPC\n"
    "在庫数: 12台\n"
    "税込単価: 150,000円\n"
    "希望購入数: 10台"
)


class ChatLoggingMiddleware(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0
        self.first_has_metadata = False
        self.first_has_body = False
        self.body_seen_after_first = False

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        
        self.count += 1
        options = context.options or {}

        print(f"\n[CHAT #{self.count}] MODEL INPUT")
        instructions = options.get("instructions") or ""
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

        combined = "\n".join(model_input)
        metadata_present = SKILL_NAME in combined
        body_present = BODY_MARKER in combined
        print(f"[OBSERVATION] Skill name present: {metadata_present}")
        print(f"[OBSERVATION] Skill body marker present: {body_present}")

        if self.count == 1:
            self.first_has_metadata = metadata_present
            self.first_has_body = body_present
        elif body_present:
            self.body_seen_after_first = True

        # ChatMiddleware で Framework 内部のモデル入力を観測する。
        # HTTP の生 JSON ではない。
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


def approve_local_skill_load(function_call: Content) -> bool:

    # 登録したローカル Skill の本文読み込みだけ自動承認する。
    # read_skill_resource や run_skill_script は承認しない。
    if (
        function_call.type != "function_call"
        or function_call.hosted
        or function_call.name != "load_skill"
    ):
        return False

    arguments = function_call.parse_arguments()
    approved = (
        isinstance(arguments, dict)
        and arguments == {"skill_name": SKILL_NAME}
    )
    if approved:
        print(f"[AUTO APPROVAL] load_skill({SKILL_NAME})")

    return approved


async def run_case(
    chat_client: OpenAIChatClient,
    title: str,
    question: str,
    *,
    enable_skills: bool,
) -> None:
    
    print("\n" + "=" * 60)
    print(f"Case: {title}")
    print(f"SkillsProvider: {enable_skills}")

    providers = []
    middleware = []
    chat_logger = ChatLoggingMiddleware()
    tool_logger = SkillToolLoggingMiddleware()

    if enable_skills:
        # 専用の Skill ディレクトリだけを検索対象とする。
        # 45-1ではリソースとスクリプトを扱わない。
        provider = SkillsProvider.from_paths(
            skill_paths=SKILL_DIR,
            resource_extensions=(),
            script_extensions=(),
            script_runner=None,
        )
        providers.append(provider)
        middleware.append(
            ToolApprovalMiddleware(
                auto_approval_rules=[approve_local_skill_load],
            )
        )

    middleware.extend([chat_logger, tool_logger])

    agent = Agent(
        client=chat_client,
        name="PurchaseAgent",
        instructions=(
            "あなたは顧客向けの商品購入案内を行う Agent です。"
            "利用可能な Skill の説明を読み、依頼に適した Skill がある場合は"
            "load_skill を使用して本文を読み込んでから作業してください。"
            "無関係な Skill は読み込まないでください。"
            "提供された情報だけを使用し、日本語で回答してください。"
            "外部システムの操作やスクリプト実行は行わないでください。"
        ),
        context_providers=providers,
        middleware=middleware,
        default_options={"store": False},
    )

    # ケース間で会話履歴を共有しない。
    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"User: {question}")

    result = await agent.run(question, session=session)

    if result.user_input_requests:
        # 想定外の承認要求は再開しない。
        print("[STATUS] Unexpected pending approval. Stopped.")
        return

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Execution Summary ===")
    print(f"Chat Calls: {chat_logger.count}")
    print(f"Tool Calls: {tool_logger.calls}")
    print(f"Initial Skill Metadata: {chat_logger.first_has_metadata}")
    print(f"Initial Skill Body Marker: {chat_logger.first_has_body}")
    print(f"Body Marker Seen Later: {chat_logger.body_seen_after_first}")
    print(f"Final Report Marker: {BODY_MARKER in result.text}")


async def main() -> None:
    skill_file = SKILL_DIR / "SKILL.md"
    if not skill_file.is_file():
        raise FileNotFoundError(f"Skill file not found: {skill_file}")

    print(f"Skill path: {skill_file}")

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        await run_case(
            chat_client, "1: Baseline (no skill)", TASK,
            enable_skills=False,
        )
        await run_case(
            chat_client, "2: Skill enabled (relevant task)", TASK,
            enable_skills=True,
        )
        await run_case(
            chat_client, "3: Skill enabled (unrelated task)",
            "こんにちは。日本語で短く挨拶してください。",
            enable_skills=True,
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
