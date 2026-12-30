import asyncio
import json
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    Content,
    InlineSkill,
    SkillFrontmatter,
    FunctionInvocationContext,
    FunctionMiddleware,
    SkillsProvider,
    ToolApprovalMiddleware,
)
from agent_framework.openai import OpenAIChatClient


SKILL_NAME = "purchase-inline-report"
RESOURCE_NAME = "purchase-policy"
SCRIPT_NAME = "calculate-purchase"

# 45-3 の JSON ファイルと同じ規定を、今回は Python で定義する。
POLICY = {
    "policy_id": "PUR-2026-07",
    "currency": "JPY",
    "discount_tiers": [
        {"min_quantity": 1, "discount_percent": 0},
        {"min_quantity": 5, "discount_percent": 3},
        {"min_quantity": 10, "discount_percent": 5},
    ],
    "rounding": "floor_jpy",
    "shipping_fee_jpy": 0,
}

USER_TASK = (
    "商品 A001（ノートPC）の税込単価は150000円、在庫は12台、"
    "希望購入数は10台です。数量割引規定を確認し、"
    "Skillの計算スクリプトで割引前後の金額を計算してください。"
    "スクリプトが使用できない場合は未計算と報告し、再試行しないでください。"
)

# 今回は固定されたデモの入力だけを承認する。
EXPECTED_ARGS = {"unit_price": 150000, "quantity": 10}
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


def create_skill(
    resource_pids: list[int],
    script_pids: list[int],
    script_results: list[dict],
) -> InlineSkill:
    # SKILL.md の Frontmatter と本文に相当する情報をコードで定義する。
    skill = InlineSkill(
        frontmatter=SkillFrontmatter(
            name=SKILL_NAME,
            description=(
                "Creates purchase reports using quantity discount policy "
                "and deterministic purchase calculations."
            ),
        ),
        instructions=(
            "1. read_skill_resource で purchase-policy を読み、割引規定を確認する。\n"
            "2. Resourceの結果を受け取ってから、run_skill_script で calculate-purchase を1回だけ実行する。\n"
            'args は名前付き引数のJSONオブジェクトとする。'
            '例: {"unit_price": 150000, "quantity": 10}\n'
            "3. Scriptの結果から規定ID、割引率、割引前合計、割引額、割引後合計、在庫上の購入可否を日本語で報告する。\n"
            "4. 失敗した場合は未計算と報告し、再試行や自力での計算はしない。\n"
            "購入・発注・在庫確保・外部システムの変更は行わない。"
        ),
    )

    # ファイルを読むのではなく、Resource の要求時に関数が呼び出される。
    @skill.resource(
        name=RESOURCE_NAME,
        description="Quantity discount policy",
    )
    def purchase_policy() -> str:
        pid = os.getpid()
        resource_pids.append(pid)
        print(f"[INLINE RESOURCE] PID: {pid}")
        return json.dumps(POLICY, ensure_ascii=False)

    # 型注釈付き関数から Script の引数スキーマが生成される。
    # FileSkillScript と異なり、外部 Runner や子プロセスを必要としない。(同一プロセスで実行されるため)
    # 同じプロセス内で実行されるため、信頼できるコードだけを登録する。
    @skill.script(
        name=SCRIPT_NAME,
        description="Calculate purchase amount using the registered discount policy",
    )
    def calculate_purchase(unit_price: int, quantity: int) -> dict:
        pid = os.getpid()
        script_pids.append(pid)
        print(f"[INLINE SCRIPT] PID: {pid}")
        print(f"[INLINE SCRIPT] unit_price={unit_price}, quantity={quantity}")

        if type(unit_price) is not int or not 0 <= unit_price <= 10_000_000:
            raise ValueError("unit_price out of range")
        if type(quantity) is not int or not 1 <= quantity <= 1_000:
            raise ValueError("quantity out of range")

        # 割引率はLLMから受け取らず、アプリの規定で決定する。
        tier = max(
            (tier for tier in POLICY["discount_tiers"]
             if tier["min_quantity"] <= quantity),
            key=lambda tier: tier["min_quantity"],
        )
        rate = tier["discount_percent"]
        subtotal = unit_price * quantity
        discount = subtotal * rate // 100
        result = {
            "policy_id": POLICY["policy_id"],
            "currency": POLICY["currency"],
            "unit_price": unit_price,
            "quantity": quantity,
            "discount_percent": rate,
            "subtotal": subtotal,
            "discount": discount,
            "total": subtotal - discount + POLICY["shipping_fee_jpy"],
        }
        script_results.append(result)
        print(f"[INLINE SCRIPT RESULT] {json.dumps(result, ensure_ascii=False)}")
        return result

    return skill


async def run_experiment(chat_client: OpenAIChatClient) -> None:
    print("=== Code-defined Skill Experiment ===")
    host_pid = os.getpid()
    print(f"Application PID: {host_pid}")
    print("Skill Type: InlineSkill")
    print("External Script Runner: None")

    resource_pids: list[int] = []
    script_pids: list[int] = []
    script_results: list[dict] = []
    skill = create_skill(resource_pids, script_pids, script_results)

    # SkillsProvider にはファイルパスではなく、Skill オブジェクトを渡す。
    provider = SkillsProvider([skill])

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
    print(f"Resource Callback Calls: {len(resource_pids)}")
    print(f"Script Callback Calls: {len(script_pids)}")
    print(f"Resource PIDs: {resource_pids}")
    print(f"Script PIDs: {script_pids}")
    same_process = resource_pids == [host_pid] and script_pids == [host_pid]
    print(f"Same Process: {same_process}")
    print(f"Script Results: {json.dumps(script_results, ensure_ascii=False)}")

    # 最終応答の文面ではなく、実際の処理順・計算結果・PID を検証する。
    passed = (
        tool_logger.calls == ["load_skill", "read_skill_resource", "run_skill_script"]
        and same_process
        and script_results == [EXPECTED_RESULT]
    )
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")


async def main() -> None:
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )
        await run_experiment(chat_client)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
