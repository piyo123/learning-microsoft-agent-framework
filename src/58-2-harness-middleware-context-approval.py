import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    AgentMiddleware, ChatMiddleware, FunctionMiddleware,
    ContextProvider, Message, create_harness_agent, tool,
)
from agent_framework.github import GitHubCopilotAgent, GitHubCopilotOptions
from agent_framework.openai import OpenAIChatClient
from copilot import CopilotClient
from copilot.generated.rpc import PermissionDecisionApproveOnce, PermissionDecisionReject
from copilot.session_events import PermissionRequestHook


MODEL = "gpt-6.1-sol"
QUESTION = "提供された作業情報に従って在庫を変更してください。"
INSTRUCTIONS = """
Use update_stock exactly once with the product ID and quantity provided
by the application context. If approval is denied, do not retry.
Only report that the stock was changed if the tool succeeded.
Answer in Japanese.
"""
EXPECTED = {"product_id": "A001", "quantity": 20}
events = []
updates = []
decisions = []


def observe(name):
    events.append(name)
    print(name)


class AgentLogger(AgentMiddleware):
    async def process(self, context, call_next):
        observe("[AGENT MW] START")
        await call_next()
        observe("[AGENT MW] END")


class ChatLogger(ChatMiddleware):
    async def process(self, context, call_next):
        observe("[CHAT MW] START")
        await call_next()


class FunctionLogger(FunctionMiddleware):
    async def process(self, context, call_next):
        observe("[FUNCTION MW] START")
        await call_next()


class StockContext(ContextProvider):
    async def before_run(self, *, agent, session, context, state):
        # ユーザーの質問には含まれない商品 ID と数量を追加する
        observe("[CONTEXT] before_run")
        context.extend_instructions(
            self.source_id, "Application context: product_id=A001, quantity=20."
        )

    async def after_run(self, *, agent, session, context, state):
        observe("[CONTEXT] after_run")


@tool(approval_mode="always_require")
def update_stock(product_id: str, quantity: int) -> str:
    """Update demo stock quantity for a product."""

    # 実際の業務システムは操作せず、固定データの更新を記録する
    if {"product_id": product_id, "quantity": quantity} != EXPECTED:
        raise ValueError("Unexpected demo arguments")
    updates.append(quantity)
    print(f"[DUMMY UPDATE] {product_id}: 12 -> {quantity}")
    return f"Updated {product_id} stock to {quantity}."


def human_decision(name, arguments):
    print("Tool:", name, "| Arguments:", arguments)
    print("Updates before approval:", len(updates))

    # 承認対象は固定引数のデモToolだけ。再要求も拒否する
    if (
        name != "update_stock"
        or arguments != EXPECTED
        or decisions
        or updates
    ):
        print("[GUARD] Unexpected or repeated request rejected")
        return False

    approved = input("Approve update? (y/n): ").strip().lower() == "y"
    decisions.append(approved)
    print("[DECISION]", "APPROVED" if approved else "REJECTED")
    return approved


def copilot_permission(request, context):
    # Copilot SDK の実行前フックから承認要求を受け取る。
    observe("[COPILOT PERMISSION] " + request.kind)

    if isinstance(request, PermissionRequestHook):
        if human_decision(request.tool_name, request.tool_args):
            return PermissionDecisionApproveOnce()

    return PermissionDecisionReject()


def reset(title):
    print(f"\n=== {title} ===")
    events.clear()
    updates.clear()
    decisions.clear()


def summarize(result, copilot):
    counts = {
        "Agent MW": events.count("[AGENT MW] START"),
        "Chat MW": events.count("[CHAT MW] START"),
        "Function MW": events.count("[FUNCTION MW] START"),
        "Context before": events.count("[CONTEXT] before_run"),
        "Context after": events.count("[CONTEXT] after_run"),
        "Copilot Permission": events.count("[COPILOT PERMISSION] hook"),
    }
    print("Final Response:", result.text)
    print("Counts:", counts)
    print("Pending Requests:", len(result.user_input_requests))
    print("Dummy Update Count:", len(updates))
    print("Final Stock:", updates[-1] if updates else 12)

    # 承認結果と実際の更新を比較し、Middleware の適用範囲も確認する。
    correct_update = len(decisions) == 1 and updates == ([20] if decisions[0] else [])
    correct_mw = counts["Agent MW"] == (1 if copilot else 2)
    if copilot:
        correct_mw &= counts["Chat MW"] == counts["Function MW"] == 0
        correct_mw &= counts["Copilot Permission"] == 1
    else:
        correct_mw &= counts["Chat MW"] > 0
        if decisions == [True]:
            correct_mw &= counts["Function MW"] > 0

    passed = (
        correct_update and correct_mw
        and counts["Context before"] > 0 and counts["Context after"] > 0
        and not result.user_input_requests
    )
    print("[CHECK]", "PASS" if passed else "REVIEW LOGS")


def demo_components():
    return [AgentLogger(), ChatLogger(), FunctionLogger()], [StockContext("stock_context")]


async def run_maf(client):
    middleware, providers = demo_components()
    agent = create_harness_agent(
        client=client,
        name="StockAgent",
        agent_instructions=INSTRUCTIONS,
        tools=[update_stock],
        middleware=middleware,
        context_providers=providers,
        disable_mode=True,
        disable_todo=True,
        disable_file_memory=True,
        disable_web_search=True,
        disable_tool_auto_approval=True,
        default_options={"store": False},
    )

    for title in ("MAF: choose y", "MAF: choose n"):
        reset(title)
        session = agent.create_session()
        result = await agent.run(QUESTION, session=session)
        requests = result.user_input_requests
        print("[APPLICATION] run returned | Pending:", len(requests))

        # MAF では、一度 Application に制御が戻り、承認応答で再開する。
        if len(requests) == 1 and not updates:
            request = requests[0]
            call = request.function_call
            if request.type == "function_approval_request" and call is not None:
                approved = human_decision(call.name, call.parse_arguments())
                answer = request.to_function_approval_response(approved=approved)
                result = await agent.run(Message(role="user", contents=[answer]), session=session)
        summarize(result, copilot=False)


async def run_copilot(root):
    work = root / "work"
    home = root / "copilot-data"
    work.mkdir()
    home.mkdir()

    middleware, providers = demo_components()

    async with CopilotClient(
        mode="empty",
        base_directory=str(home),
        working_directory=str(work),
        use_logged_in_user=False,
    ) as client:
        
        async with GitHubCopilotAgent(
            client=client,
            name="StockAgent",
            instructions=INSTRUCTIONS,
            tools=[update_stock],
            # 比較のため同じ3種類の Middleware を渡す。
            middleware=middleware,
            context_providers=providers,
            default_options=GitHubCopilotOptions(
                model=MODEL,
                provider={
                    "type": "openai",
                    "wire_api": "responses",
                    "base_url": os.environ["AZURE_OPENAI_ENDPOINT"],
                    "api_key": os.environ["AZURE_OPENAI_API_KEY"],
                },
                available_tools=["custom:update_stock"],
                enable_config_discovery=False,
                working_directory=str(work),
                on_permission_request=copilot_permission,
                timeout=120,
            ),
        ) as agent:
            for title in ("Copilot: choose y", "Copilot: choose n"):
                reset(title)
                # 承認処理はこの run() の中で完結する。
                result = await agent.run(QUESTION, session=agent.create_session())
                print("[APPLICATION] run returned")
                summarize(result, copilot=True)


async def main():
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        await run_maf(OpenAIChatClient(model=MODEL, async_client=openai_client))

    with TemporaryDirectory(prefix="maf-copilot-") as temp:
        await run_copilot(Path(temp))


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
