import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentContext,
    AgentLoopMiddleware,
    AgentMiddleware,
    AgentResponse,
    Content,
    Message,
    ToolApprovalMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


@dataclass
class Inventory:
    quantity: int = 12
    read_calls: int = 0
    update_calls: int = 0


class IterationLoggingMiddleware(AgentMiddleware):
    """ AgentLoopMiddleware の内側で各反復を観測する。"""

    def __init__(self) -> None:
        self.application_run = 0
        self.iteration = 0
        self.total_iterations = 0

    def start_application_run(self) -> None:
        self.application_run += 1
        self.iteration = 0

    async def process(
        self,
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.iteration += 1
        self.total_iterations += 1
        print(
            f"\n[ITERATION #{self.iteration}] START "
            f"(Application Run #{self.application_run})"
        )

        await call_next()

        print(f"[ITERATION #{self.iteration}] END")

        if isinstance(context.result, AgentResponse):
            print(context.result.text)
            print(
                f"[PENDING REQUESTS] "
                f"{len(context.result.user_input_requests)}"
            )


def handle_approval(request: Content) -> bool:
    """実験で想定した更新要求だけを人間に提示する。"""

    if request.type != "function_approval_request":
        raise RuntimeError(f"Unexpected request: {request.type}")

    function_call = request.function_call
    if function_call is None:
        raise RuntimeError("Function call is missing.")

    arguments = function_call.parse_arguments()

    print("\n=== Approval Required ===")
    print(f"Request ID: {request.id}")
    print(f"Tool: {function_call.name}")
    print(json.dumps(arguments, ensure_ascii=False, indent=2))

    # 承認対象は固定のデモToolと引数に限定する。
    # 実運用では認証・認可も行う。承認は認可の代わりではない。
    if (
        function_call.type != "function_call"
        or function_call.hosted
        or function_call.name != "update_stock"
        or not isinstance(arguments, dict)
        or set(arguments) != {"product_id", "quantity"}
        or arguments["product_id"] != "A001"
        or type(arguments["quantity"]) is not int
        or arguments["quantity"] != 20
    ):
        print("[APPROVAL] Unexpected call denied")
        return False

    while True:
        choice = input("Approve this tool call? (y/n): ").strip().lower()
        if choice in {"y", "n"}:
            return choice == "y"
        print("y または n を入力してください。")


async def run_case(
    chat_client: OpenAIChatClient,
    title: str,
) -> None:
    
    print("\n" + "=" * 60)
    print(f"Case: {title}")

    # ケースごとに状態、Tool、Agent、Sessionを新しく作成する。
    inventory = Inventory()
    logger = IterationLoggingMiddleware()
    predicate_calls = 0
    next_message_calls = 0
    decision_submitted = False

    @tool
    def get_stock(product_id: str) -> dict:
        """Get the current stock quantity for product A001."""

        inventory.read_calls += 1
        print(f"[TOOL] get_stock({product_id})")
        if product_id != "A001":
            return {"success": False, "error_code": "PRODUCT_NOT_FOUND"}
        return {
            "success": True,
            "product_id": product_id,
            "quantity": inventory.quantity,
        }

    @tool(approval_mode="always_require")
    def update_stock(product_id: str, quantity: int) -> dict:
        """Set the stock quantity for product A001 to 20."""

        # デモの対象と数量を Tool 側でも制限する。
        if product_id != "A001" or type(quantity) is not int or quantity != 20:
            return {"success": False, "error_code": "INVALID_UPDATE"}

        inventory.update_calls += 1
        inventory.quantity = quantity
        print(f"[TOOL] update_stock({product_id}, {quantity})")
        return {
            "success": True,
            "product_id": product_id,
            "quantity": inventory.quantity,
        }

    def should_continue(
        *,
        iteration: int,
        last_result: AgentResponse,
        **kwargs,
    ) -> bool:
        nonlocal predicate_calls
        predicate_calls += 1

        # この実験では初回の通常応答の後に更新を要求する。
        # 承認待ちの場合、Framework はこの predicate を呼ぶ前に
        # AgentLoopMiddleware を抜け、承認要求のためアプリケーションに制御を戻す。
        # 承認応答を送信した後は追加の反復を行わない。
        keep_going = not decision_submitted and iteration == 1
        print(
            f"[PREDICATE] application_run={logger.application_run}, "
            f"iteration={iteration}, continue={keep_going}"
        )
        return keep_going

    def next_message(*, iteration: int, **kwargs) -> str:
        nonlocal next_message_calls
        next_message_calls += 1
        message = (
            "第2段階：update_stockを使用して、"
            "商品A001の在庫数を20台に変更してください。"
            "Tool Callは1回だけ要求し、承認が必要な場合は待ってください。"
        )
        print(f"[NEXT MESSAGE] after iteration={iteration}: {message}")
        return message

    loop = AgentLoopMiddleware(
        should_continue,
        max_iterations=4,
        next_message=next_message,

        # 同じSessionの履歴を維持し、承認要求との対応を失わない。
        fresh_context=False,
        
        inject_progress=False,
        return_final_only=True,
    )

    # 自動承認ルールは設定しない。
    approval = ToolApprovalMiddleware()

    agent = Agent(
        client=chat_client,
        name="InventoryAgent",
        instructions=(
            "あなたは在庫管理Agentです。"
            "第1段階ではget_stockだけを1回呼び出し、"
            "現在の在庫数と次の作業予定を報告して応答を終了してください。"
            "第2段階の指示が届くまでupdate_stockを呼び出さないでください。"
            "第2段階では指定されたupdate_stockを1回だけ要求してください。"
            "承認結果を受け取ったら、Tool実行結果または拒否に基づき"
            "最終結果を日本語で報告してください。"
            "承認拒否時は再試行しないでください。"
            "Toolが成功していないのに変更されたと報告しないでください。"
        ),
        tools=[get_stock, update_stock],

        # ループを一番外側に配置し、未解決の承認要求を外へ返せるようにする。
        # AgentLoopMiddleware
        # └─ IterationLoggingMiddleware
        #     └─ ToolApprovalMiddleware
        #         └─ Agent
        middleware=[loop, logger, approval],
        default_options={"store": False},
    )

    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"Initial Stock: {inventory.quantity}")

    task = (
        "商品A001の在庫数を20台に変更したいです。"
        "第1段階ではget_stockで現在の在庫数だけを確認し、"
        "変更予定を報告して終了してください。"
    )

    logger.start_application_run()
    print("\n[APPLICATION] agent.run() #1 START")
    result = await agent.run(task, session=session)
    print("[APPLICATION] agent.run() #1 END")

    requests = result.user_input_requests
    print("\n=== Approval Boundary ===")
    print(f"Pending Requests: {len(requests)}")
    print(f"Predicate Calls: {predicate_calls}")
    print(f"Next Message Calls: {next_message_calls}")
    print(f"Stock before decision: {inventory.quantity}")
    print(f"Update Executions before decision: {inventory.update_calls}")

    # 想定外の複数要求や承認待ちなしの場合は再開せず終了する。
    # 更新実行前に人間の確認へ戻ってきたことを確認する。
    if len(requests) != 1 or inventory.update_calls != 0:
        print("[STATUS] Expected one pending approval and no update.")
        print("[STATUS] Experiment stopped without submitting an approval.")
        return

    if predicate_calls != 1 or next_message_calls != 1:
        print("[NOTE] Model did not follow the expected two-stage sequence.")

    request = requests[0]
    approved = handle_approval(request)
    response = request.to_function_approval_response(approved=approved)
    decision_submitted = True
    print(f"[APPROVAL] {'Approved once' if approved else 'Rejected'}")

    # 新たな agent.run()。同じ Session と対応する承認応答で再開する。
    # 中断した Python の while へ復帰するわけではなく、
    # AgentLoopMiddleware の新しい呼び出しになる。
    logger.start_application_run()
    print("\n[APPLICATION] agent.run() #2 START")
    result = await agent.run(
        Message(role="user", contents=[response]),
        session=session,
    )
    print("[APPLICATION] agent.run() #2 END")

    if result.user_input_requests:
        # モデルが追加の承認を要求しても、このデモでは再開しない。
        print("[STATUS] Unexpected additional approval request. Stopped.")

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Execution Summary ===")
    print(f"Application Agent Runs: {logger.application_run}")
    print(f"Agent Iterations: {logger.total_iterations}")
    print(f"Predicate Calls: {predicate_calls}")
    print(f"Next Message Calls: {next_message_calls}")
    print(f"Manual decision: {approved}")
    print(f"Stock Read Executions: {inventory.read_calls}")
    print(f"Stock Update Executions: {inventory.update_calls}")
    print(f"Final Stock: {inventory.quantity}")
    print(f"Remaining Approval Requests: {len(result.user_input_requests)}")

    expected_quantity = 20 if approved else 12
    expected_updates = 1 if approved else 0
    passed = (
        logger.application_run == 2
        and logger.total_iterations == 3
        and predicate_calls == 2
        and next_message_calls == 1
        and inventory.read_calls == 1
        and inventory.quantity == expected_quantity
        and inventory.update_calls == expected_updates
        and not result.user_input_requests
    )
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")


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

        await run_case(chat_client, "1: Approve (choose y)")
        await run_case(chat_client, "2: Reject (choose n)")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
