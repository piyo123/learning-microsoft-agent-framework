import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from agent_framework import (
    AgentMiddleware, ChatMiddleware, FunctionMiddleware, ContextProvider, tool,
)
from agent_framework.anthropic import ClaudeAgent


MODEL = "claude-sonnet-5"
EXPECTED = {"product_id": "A001", "quantity": 20}
CONTEXT_MARKER = "STOCK-CONTEXT-DEMO"
events = []
updates = []
decisions = []


def observe(event):
    events.append(event)
    print(event)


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
        observe("[CONTEXT] before_run")
        context.extend_instructions(
            self.source_id, f"Application context code: {CONTEXT_MARKER}."
        )

    async def after_run(self, *, agent, session, context, state):
        observe("[CONTEXT] after_run")


@tool(approval_mode="always_require")
def update_stock(product_id: str, quantity: int) -> str:
    """Update a dummy stock record for a product."""
    # 実システムは操作せず、固定引数のデモ更新だけを記録する。
    if {"product_id": product_id, "quantity": quantity} != EXPECTED:
        raise ValueError("Unexpected demo arguments")
    updates.append(quantity)
    print(f"[DUMMY UPDATE] {product_id}: 12 -> {quantity}")
    return f"Updated {product_id} stock to {quantity}."


async def approve_function(call):
    # SDK 内の MCP Tool 実行前に、MAF アダプターから呼び出される。
    # 引数は PermissionRequestHook ではなく MAFのFunction Call Content。
    observe("[CLAUDE APPROVAL]")

    arguments = call.parse_arguments()
    
    print("Tool:", call.name, "| Arguments:", arguments)
    print("Updates before approval:", len(updates))

    if call.name != "update_stock" or arguments != EXPECTED or decisions or updates:
        print("[GUARD] Unexpected or repeated request rejected")
        return False

    approved = (await asyncio.to_thread(input, "Approve update? (y/n): ")).strip().lower() == "y"
    decisions.append(approved)
    
    print("[DECISION]", "APPROVED" if approved else "REJECTED")
    
    return approved


async def run_case(agent, expected_approval):
    for records in (events, updates, decisions):
        records.clear()
    print(f"\n=== Claude: choose {'y' if expected_approval else 'n'} ===")

    # Context Provider が適用されなくても承認の実験ができるよう、引数は明示する。
    # Provider の適用有無は独立したマーカーで観察する。
    print("[APPLICATION] agent.run() START")

    result = await agent.run(
        "商品A001の在庫数をupdate_stockで20に変更してください。"
        "Application context codeがあれば最後に記載してください。",
        session=agent.create_session(),
    )
    
    print("[APPLICATION] agent.run() END")
    print("Response:", result.text)

    counts = {
        "Agent MW": events.count("[AGENT MW] START"),
        "Chat MW": events.count("[CHAT MW] START"),
        "Function MW": events.count("[FUNCTION MW] START"),
        "Context before": events.count("[CONTEXT] before_run"),
        "Context after": events.count("[CONTEXT] after_run"),
        "Claude Approval": events.count("[CLAUDE APPROVAL]"),
    }

    print("Counts:", counts)
    print("Context marker in answer:", CONTEXT_MARKER in result.text)
    print("Pending Requests:", len(result.user_input_requests))
    print("Dummy Update Count:", len(updates))
    print("Final Stock:", updates[-1] if updates else 12)
    
    passed = (decisions == [expected_approval]
              and counts["Claude Approval"] == 1
              and updates == ([20] if expected_approval else [])
              and not result.user_input_requests)
    
    print("[APPROVAL CHECK]", "PASS" if passed else "FAIL")


async def main():
    with TemporaryDirectory(prefix="maf-claude-") as temp:
        work, config = Path(temp) / "work", Path(temp) / "config"
        work.mkdir()
        config.mkdir()

        async with ClaudeAgent(
            name="StockAgent",
            instructions="""
                Use update_stock exactly once with the given product ID and quantity.
                If execution is denied or fails, report it and do not retry.
                Include the application context code only if supplied.
                Answer in Japanese. Never use other tools.
            """,
            tools=[update_stock],
            middleware=[AgentLogger(), ChatLogger(), FunctionLogger()],
            context_providers=[StockContext("stock_context")],
            default_options={
                "model": MODEL,
                "cwd": str(work),
                "env": {"CLAUDE_CONFIG_DIR": str(config)},
                "tools": [],
                "setting_sources": [],
                "strict_mcp_config": True,
                "permission_mode": "default",
                "max_turns": 6,
                # human-in-the-loop は run() 中のコールバックで完結する。
                "on_function_approval": approve_function,
            },
        ) as agent:
            await run_case(agent, True)
            await run_case(agent, False)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
