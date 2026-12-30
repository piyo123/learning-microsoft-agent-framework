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
    Message,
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

# 今回は固定されたデモの入力だけを手動承認の対象にする。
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


def auto_approve_read_only_call(function_call: Content) -> bool:

    # Framework 標準の読み取り専用 Skill Tool の自動承認ルールを利用する。
    # load_skill / read_skill_resource が対象。run_skill_script は対象外。
    if not SkillsProvider.read_only_tools_auto_approval_rule(function_call):
        return False

    # 標準ルールはTool名に基づくため、この実験では対象SkillとResourceも限定する。
    arguments = function_call.parse_arguments()
    allowed = {
        "load_skill": {"skill_name": SKILL_NAME},
        "read_skill_resource": {
            "skill_name": SKILL_NAME, "resource_name": RESOURCE_NAME,
        },
    }
    approved = (
        function_call.name in allowed
        and isinstance(arguments, dict)
        and arguments == allowed[function_call.name]
    )
    if approved:
        print(f"[AUTO APPROVAL] {function_call.name}: {arguments}")
    return approved


def is_expected_script_call(function_call: Content) -> bool:

    # 想定外の Skill、Script、引数を承認しない。
    if (
        function_call.type != "function_call"
        or function_call.hosted
        or function_call.name != "run_skill_script"
    ):
        return False

    arguments = function_call.parse_arguments()
    if not isinstance(arguments, dict):
        return False
    if set(arguments) != {"skill_name", "script_name", "args"}:
        return False
    args = arguments["args"]
    return (
        arguments["skill_name"] == SKILL_NAME
        and arguments["script_name"] == SCRIPT_NAME
        and isinstance(args, dict)
        and set(args) == set(EXPECTED_ARGS)
        and all(type(value) is int for value in args.values())
        and args == EXPECTED_ARGS
    )


def handle_approval(request: Content) -> bool:
    function_call = request.function_call
    if (
        request.type != "function_approval_request"
        or function_call is None
        or not is_expected_script_call(function_call)
    ):
        raise RuntimeError("Unexpected approval request.")

    print("\n=== Script Approval Required ===")
    print(f"Request ID: {request.id}")
    print(f"Tool: {function_call.name}")
    print(json.dumps(function_call.parse_arguments(), ensure_ascii=False, indent=2))

    # 継続承認は保存せず、今回の呼び出しだけを承認する。
    while True:
        decision = input("Approve this script execution? (y/n): ").strip().lower()
        if decision in {"y", "n"}:
            return decision == "y"
        print("y または n を入力してください。")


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
    # FileSkillScript と異なり、外部 Runner や子プロセスを必要としない。(同一プロセス上で実行されるため)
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

        # 割引率は LLM から受け取らず、コード内で指定する規定で決定する。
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


async def run_case(chat_client: OpenAIChatClient, title: str) -> None:
    print("\n" + "=" * 60)
    print(f"Case: {title}")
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
            "承認が拒否された場合や実行に失敗した場合は未計算と報告し、"
            "再試行や自力での計算はしないでください。"
            "日本語で回答してください。"
        ),
        context_providers=[provider],
        middleware=[
            ToolApprovalMiddleware(auto_approval_rules=[auto_approve_read_only_call]),
            chat_logger,
            tool_logger,
        ],
        default_options={"store": False},
    )

    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"User: {USER_TASK}")

    print("\n[APPLICATION] agent.run() #1 START")
    result = await agent.run(USER_TASK, session=session)
    print("[APPLICATION] agent.run() #1 END")

    requests = result.user_input_requests
    print("\n=== Approval Boundary ===")
    print(f"Pending Requests: {len(requests)}")
    print(f"Tool Calls before decision: {tool_logger.calls}")
    print(f"Resource Callback Calls before decision: {len(resource_pids)}")
    print(f"Script Callback Calls before decision: {len(script_pids)}")
    print(f"Script Results before decision: {script_results}")

    # 承認が必要な段階で、実際の Script 実行がまだないことを確認する。
    # 想定外の要求や複数要求の場合は、承認・再開をせず終了する。
    if (
        len(requests) != 1
        or tool_logger.calls != ["load_skill", "read_skill_resource"]
        or resource_pids != [host_pid]
        or script_pids
        or script_results
    ):
        print("[STATUS] REVIEW LOGS: Unexpected approval boundary; stopped.")
        return

    request = requests[0]
    if (
        request.type != "function_approval_request"
        or request.function_call is None
        or not is_expected_script_call(request.function_call)
    ):
        print("[STATUS] REVIEW LOGS: Unexpected approval request; stopped.")
        return

    approved = handle_approval(request)
    response = request.to_function_approval_response(approved=approved)
    print(f"[APPROVAL] {'Approved once' if approved else 'Rejected'}")

    # 同じ Session に、元の Request と対応する承認応答を送信する。
    # Script をアプリから直接呼び出すのではなく、Framework に実行を委ねる。
    print("\n[APPLICATION] agent.run() #2 START")
    result = await agent.run(
        Message(role="user", contents=[response]),
        session=session,
    )
    print("[APPLICATION] agent.run() #2 END")

    if result.user_input_requests:
        print("[STATUS] REVIEW LOGS: Additional approval requested; stopped.")
        return

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Execution Summary ===")
    print("Application Agent Runs: 2")
    print(f"Chat Calls: {chat_logger.count}")
    print(f"Tool Calls: {tool_logger.calls}")
    print(f"Manual Approval Requests: 1")
    print(f"Manual Decision: {approved}")
    print(f"Resource Callback Calls: {len(resource_pids)}")
    print(f"Script Callback Calls: {len(script_pids)}")
    print(f"Remaining Approval Requests: {len(result.user_input_requests)}")
    print(f"Script Results: {json.dumps(script_results, ensure_ascii=False)}")

    # 承認後だけ Script が1回実行されることを確認する。
    # LLM の最終回答の文面についてはログを目視確認する。
    expected_calls = ["load_skill", "read_skill_resource"]
    if approved:
        expected_calls.append("run_skill_script")

    passed = (
        tool_logger.calls == expected_calls
        and resource_pids == [host_pid]
        and script_pids == ([host_pid] if approved else [])
        and script_results == ([EXPECTED_RESULT] if approved else [])
        and not result.user_input_requests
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
        await run_case(chat_client, "1: Approve script (choose y)")
        await run_case(chat_client, "2: Reject script (choose n)")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
