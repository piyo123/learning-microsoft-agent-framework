import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    Content,
    FileSkill,
    FileSkillScript,
    FunctionInvocationContext,
    FunctionMiddleware,
    SkillsProvider,
    ToolApprovalMiddleware,
)
from agent_framework.openai import OpenAIChatClient


SKILL_NAME = "purchase-script-report"
SKILL_DIR = Path(__file__).resolve().parent / "skills" / SKILL_NAME
RESOURCE_NAME = "references/purchase-policy.json"
SCRIPT_NAME = "scripts/calculate-purchase.py"

USER_TASK = (
    "商品 A001（ノートPC）の税込単価は150000円、在庫は12台、"
    "希望購入数は10台です。数量割引規定を確認し、"
    "Skillの計算スクリプトで割引前後の金額を計算してください。"
    "スクリプトが使用できない場合は未計算と報告し、再試行しないでください。"
)

# 今回は固定されたデモの入力だけを承認する。
EXPECTED_ARGS = ["150000", "10"]
EXPECTED_RESULT = {
    "policy_id": "PUR-2026-07",
    "currency": "JPY",
    "unit_price": 150000,
    "quantity": 10,
    "discount_percent": 5,
    "subtotal": 1500000,
    "discount": 75000,
    "total": 1425000,
}


class ChatLoggingMiddleware(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0

    async def process(
        self, context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        options = context.options or {}
        print(f"\n[CHAT #{self.count}] MODEL INPUT")

        if self.count == 1:
            print(f"Instructions:\n{options.get('instructions')}")
            print("Tools:", [
                getattr(tool, "name", type(tool).__name__)
                for tool in (options.get("tools") or [])
            ])

        for message in context.messages:
            for content in message.contents:
                if content.type == "text":
                    print(f"[{message.role}] {content.text}")
                elif content.type == "function_call":
                    print(f"[function_call] {content.name}: {content.arguments}")
                elif content.type == "function_result":
                    print(f"[function_result] {content.result}")

        await call_next()


class SkillToolLoggingMiddleware(FunctionMiddleware):
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def process(
        self, context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        name = context.function.name
        self.calls.append(name)
        print(f"\n[TOOL START] {name}")
        print(f"Arguments: {context.arguments}")
        try:
            await call_next()
        except Exception as exc:
            print(f"[TOOL ERROR] {type(exc).__name__}: {exc}")
            raise
        print(f"[TOOL END] {name}")


def auto_approve_demo_call(function_call: Content) -> bool:

    # 登録した固定の Skill、Resource、Script、引数だけを自動承認する。
    # 実際の業務で一般的なスクリプト実行を全面自動承認する意図ではない。
    if function_call.type != "function_call" or function_call.hosted:
        return False
    arguments = function_call.parse_arguments()
    if not isinstance(arguments, dict):
        return False

    allowed = {
        "load_skill": {"skill_name": SKILL_NAME},
        "read_skill_resource": {
            "skill_name": SKILL_NAME, "resource_name": RESOURCE_NAME,
        },
        "run_skill_script": {
            "skill_name": SKILL_NAME, "script_name": SCRIPT_NAME,
            "args": EXPECTED_ARGS,
        },
    }
    approved = (
        function_call.name in allowed
        and arguments == allowed[function_call.name]
    )
    if approved:
        print(f"[AUTO APPROVAL] {function_call.name}: {arguments}")
    return approved


class LocalScriptRunner:
    """固定された学習用スクリプトだけを実行するRunner。"""

    def __init__(self) -> None:
        self.process_launches = 0
        self.results: list[dict] = []

    async def __call__(
        self,
        skill: FileSkill,
        script: FileSkillScript,
        args: dict | list[str] | None = None,
    ) -> dict:
        
        # SDK が解決したオブジェクトを受け取り、アプリでも対象を検証する。
        if skill.frontmatter.name != SKILL_NAME or script.name != SCRIPT_NAME:
            raise ValueError("Unexpected skill or script")
        if not isinstance(args, list) or args != EXPECTED_ARGS:
            raise ValueError("Unexpected script arguments")

        expected = (SKILL_DIR / SCRIPT_NAME).resolve(strict=True)
        script_path = Path(script.full_path).resolve(strict=True)
        if script_path != expected or not script_path.is_relative_to(
            SKILL_DIR.resolve(strict=True)
        ):
            raise ValueError("Unexpected script path")

        # 子プロセスに Azure OpenAI の認証情報などを継承させない。
        # Windows のプロセス起動に必要になり得る変数だけを残す。
        child_env = {
            key: value for key, value in os.environ.items()
            if key.casefold() in {"systemroot", "windir", "temp", "tmp"}
        }

        # shell を使わず、固定 Python と固定スクリプトを引数配列で実行する。
        # -I / -S はPython の import 環境を制限するが、OS の Sandbox ではない。
        command = [sys.executable, "-I", "-S", str(script_path), *args]

        print("\n[RUNNER] Launching subprocess")
        print(f"Skill: {skill.frontmatter.name}")
        print(f"Script: {script_path}")
        print(f"Command: {command}")
        self.process_launches += 1

        # ブロッキングする subprocess.run を別スレッドに委ねる。
        completed = await asyncio.to_thread(
            subprocess.run,
            command,
            shell=False,
            cwd=str(script_path.parent),
            env=child_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=True,
        )
        print(f"[RUNNER] Return code: {completed.returncode}")
        print(f"[RUNNER] STDOUT: {completed.stdout.strip()}")

        result = json.loads(completed.stdout)
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")
        self.results.append(result)

        # Framework が Tool result に変換し、LLM に返す。
        return result


async def run_case(
    chat_client: OpenAIChatClient, title: str, *, enable_runner: bool,
) -> None:
    print("\n" + "=" * 60)
    print(f"Case: {title}")
    print(f"Script Runner: {enable_runner}")

    runner = LocalScriptRunner()
    provider = SkillsProvider.from_paths(
        skill_paths=SKILL_DIR,
        resource_extensions=(".json",),
        resource_filter=lambda name, path: (
            name == SKILL_NAME and path == RESOURCE_NAME
        ),
        script_extensions=(".py",),
        script_filter=lambda name, path: (
            name == SKILL_NAME and path == SCRIPT_NAME
        ),
        search_depth=2,
        script_runner=runner if enable_runner else None,
    )

    chat_logger = ChatLoggingMiddleware()
    tool_logger = SkillToolLoggingMiddleware()

    agent = Agent(
        client=chat_client,
        name="PurchaseScriptAgent",
        instructions=(
            "あなたは顧客向けの商品購入案内を行うAgentです。"
            "適切なSkillをload_skillで読み込み、そのResourceを確認した後、"
            "Skillの計算スクリプトを必ず1回だけ要求してください。"
            "計算結果はスクリプトの出力だけを使用し、"
            "失敗した場合は未計算と報告して再試行しないでください。"
            "日本語で回答してください。"
        ),
        context_providers=[provider],
        middleware=[
            ToolApprovalMiddleware(auto_approval_rules=[auto_approve_demo_call]),
            chat_logger,
            tool_logger,
        ],
        default_options={"store": False},
    )

    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"User: {USER_TASK}")

    result = await agent.run(USER_TASK, session=session)
    if result.user_input_requests:
        print("[STATUS] Unexpected pending approval; stopped.")
        return

    print("\n=== Final Response ===")
    print(result.text)
    print("\n=== Execution Summary ===")
    print(f"Chat Calls: {chat_logger.count}")
    print(f"Tool Calls: {tool_logger.calls}")
    print(f"Subprocess Launches: {runner.process_launches}")
    print(f"Script Results: {json.dumps(runner.results, ensure_ascii=False)}")

    expected_calls = ["load_skill", "read_skill_resource", "run_skill_script"]

    # Tool 呼び出しと実際の子プロセス起動を区別する。
    # 最終応答の全文の正確性を自動判定するテストではない。
    passed = (
        tool_logger.calls == expected_calls
        and chat_logger.count == 4
        and runner.process_launches == (1 if enable_runner else 0)
        and runner.results == ([EXPECTED_RESULT] if enable_runner else [])
    )
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")


async def main() -> None:
    for filename in ("SKILL.md", RESOURCE_NAME, SCRIPT_NAME):
        path = SKILL_DIR / filename
        if not path.is_file():
            raise FileNotFoundError(path)
        print(f"File: {path}")

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )
        
        await run_case(chat_client, "1: No script runner", enable_runner=False)
        await run_case(chat_client, "2: Local script runner", enable_runner=True)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
