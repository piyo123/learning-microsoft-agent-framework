import asyncio
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, MCPStdioTool, create_harness_agent, tool
from agent_framework.github import GitHubCopilotAgent, GitHubCopilotOptions
from agent_framework.openai import OpenAIChatClient
from copilot import CopilotClient
from copilot.generated.rpc import (
    PermissionDecisionApproveOnce,
    PermissionDecisionUserNotAvailable,
)
from copilot.session_events import PermissionRequestCustomTool, PermissionRequestMcp


SERVER = Path(__file__).with_name("58-1-purchase-mcp-server.py").resolve()
MODEL = "gpt-6.1-sol"
QUESTION = "商品A001の単価と2台分の合計金額を確認してください。"
INSTRUCTIONS = """
Use the MCP tool get_price once to retrieve the unit price of A001.
Then use the custom function calculate_total once with the retrieved
unit price and quantity 2. Do not calculate or guess the price yourself.
If a tool fails, report the failure without retrying.
Start your Japanese answer with 【購入確認】.
Do not place orders or modify any data.
"""
CALCULATIONS = []


@tool(approval_mode="never_require")
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    CALCULATIONS.append((unit_price, quantity))
    total = unit_price * quantity
    print(f"[FUNCTION TOOL] calculate_total({unit_price}, {quantity}) = {total}")
    return total


def approve_demo_tools(request, context):
    # 登録済みの Function Tool と MCP Tool だけを許可する。
    allowed = (
        isinstance(request, PermissionRequestCustomTool)
        and request.tool_name == "calculate_total"
    ) or (
        isinstance(request, PermissionRequestMcp)
        and request.server_name == "inventory"
        and request.tool_name == "inventory-get_price" # Copilot Runtme が MCP Tool 名に Server 名(この場合は inventory)を追加している
    )

    print("[PERMISSION]", request.kind, "ALLOW" if allowed else "DENY")

    return (
        PermissionDecisionApproveOnce()
        if allowed
        else PermissionDecisionUserNotAvailable()
    )


async def run_case(title, agent, log_path):
    print(f"\n=== {title} ===")
    print("Agent Type:", type(agent).__name__)
    CALCULATIONS.clear()

    response = await agent.run(QUESTION, session=agent.create_session())

    records = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ] if log_path.exists() else []

    print("MCP Server Calls:", records)
    print("Function Calls:", CALCULATIONS)
    print(response.text)

    # LLM の自己申告ではなく、実際の Tool 実行記録を確認する。
    passed = (
        len(records) == 1
        and records[0]["product_id"] == "A001"
        and records[0]["price"] == 150000
        and CALCULATIONS == [(150000, 2)]
        and response.text.strip().startswith("【購入確認】")
        and "300000" in response.text.replace(",", "")
    )
    print("[CHECK]", "PASS" if passed else "FAIL")


async def run_maf(root):
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(model=MODEL, async_client=openai_client)

        for harness in (False, True):
            title = "MAF Harness" if harness else "Basic Agent"
            log_path = root / f"maf-{harness}.jsonl"

            # Basic Agent と MAF Harnessは MAF の MCPStdioTool で接続する。
            async with MCPStdioTool(
                name="inventory",
                command=sys.executable,
                args=[str(SERVER), str(log_path)],
                allowed_tools=["get_price"],
                approval_mode="never_require",
                load_prompts=False,
            ) as inventory:
                
                print("\n[MAF DISCOVERY]", [f.name for f in inventory.functions])
                tools = [inventory, calculate_total]

                if harness:
                    # MCP との連携に集中するため、他の Harness 機能を無効にする。
                    agent = create_harness_agent(
                        client=chat_client,
                        name="PurchaseAgent",
                        agent_instructions=INSTRUCTIONS,
                        tools=tools,
                        disable_mode=True,
                        disable_todo=True,
                        disable_file_memory=True,
                        disable_web_search=True,
                        default_options={"store": False},
                    )
                else:
                    agent = Agent(
                        client=chat_client,
                        name="PurchaseAgent",
                        instructions=INSTRUCTIONS,
                        tools=tools,
                        default_options={"store": False},
                    )
                await run_case(title, agent, log_path)


async def run_copilot(root):
    log_path = root / "copilot.jsonl"
    work = root / "work"
    home = root / "copilot-data"
    work.mkdir()
    home.mkdir()

    async with CopilotClient(
        mode="empty",
        base_directory=str(home),
        working_directory=str(work),
        use_logged_in_user=False,
    ) as client:
        
        async with GitHubCopilotAgent(
            client=client,
            name="PurchaseAgent",
            instructions=INSTRUCTIONS,
            tools=[calculate_total],
            default_options=GitHubCopilotOptions(
                model=MODEL,
                provider={
                    "type": "openai",
                    "wire_api": "responses",
                    "base_url": os.environ["AZURE_OPENAI_ENDPOINT"],
                    "api_key": os.environ["AZURE_OPENAI_API_KEY"],
                },
                # MCPStdioTool ではなく、Copilot Runtime に接続設定を渡す。
                mcp_servers={
                    "inventory": {
                        "type": "stdio",
                        "command": sys.executable,
                        "args": [str(SERVER), str(log_path)],
                        "tools": ["get_price"],
                    }
                },
                # MCP と登録した Function Tool だけをモデルに公開する。
                available_tools=["mcp:*", "custom:calculate_total"],
                enable_config_discovery=False,
                working_directory=str(work),
                on_permission_request=approve_demo_tools,
                timeout=120,
            ),
        ) as agent:
            await run_case("Copilot Harness", agent, log_path)


async def main():
    print("Application PID:", os.getpid())
    print("User:", QUESTION)
    with TemporaryDirectory(prefix="maf-mcp-") as temp:
        root = Path(temp)
        await run_maf(root)
        await run_copilot(root)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
