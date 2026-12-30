import asyncio
import os
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from agent_framework import tool
from agent_framework.anthropic import ClaudeAgent


calls = []


@tool(approval_mode="never_require")
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    price = {"A001": 150000}[product_id]
    calls.append(("get_price", product_id))
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


@tool(approval_mode="never_require")
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    total = unit_price * quantity
    calls.append(("calculate_total", unit_price, quantity))
    print(f"[TOOL] calculate_total({unit_price}, {quantity}) = {total}")
    return total


async def main():
    for package in ("agent-framework-core", "agent-framework-claude", "claude-agent-sdk"):
        print(f"{package}: {version(package)}")

    model = "claude-sonnet-5"
    print("Model:", model)

    with TemporaryDirectory(prefix="maf-claude-") as temp:
        work = Path(temp) / "work"
        config = Path(temp) / "config"
        work.mkdir()
        config.mkdir()

        # Claude Agent SDK を使用して Claude を Harness として利用する実験
        # Claude Agent SDK の ClaudeSDKClient を直接渡さず、MAF に Claude の Session 管理を任せる。
        # Function Tool はアダプターにより SDK の MCP Tool へ変換される。
        # 環境変数は自動的に読み込まれる
        #   CLAUDE_CODE_USE_FOUNDRY=1   Microsoft Foundry を接続先として選択することを宣言する
        #   ANTHROPIC_FOUNDRY_RESOURCE: Resource Name のみを指定する。https://<resource_name>.services.ai.azure.com/anthropic に自動的に補完される。
        #   ANTHROPIC_FOUNDRY_API_KEY
        async with ClaudeAgent(
            name="PriceAgent",
            instructions="""
                You are a product information agent.
                Use get_price to retrieve prices and calculate_total for totals.
                Use only verified information. If the price is unknown, ask the user.
                Never place orders or modify external systems. Answer in Japanese.
            """,
            tools=[get_price, calculate_total],
            default_options={
                "model": model,
                "cwd": str(work),
                "env": {"CLAUDE_CONFIG_DIR": str(config)},
                # 組み込みToolや既存の設定・MCP Server を読み込まない。
                "tools": [],
                "setting_sources": [],
                "strict_mcp_config": True,
                "permission_mode": "default",
                "max_turns": 6,
            },
        ) as agent:
            
            session = agent.create_session()
            follow_up = (
                "先ほどの商品の単価を再取得せず、既知の単価を使って"
                "5台分の合計金額をcalculate_totalで計算してください。"
                "単価が不明ならToolを実行せず質問してください。"
            )
            cases = [
                ("1: Initial request", "商品A001の単価をget_priceで確認してください。", session,
                 [("get_price", "A001")]),
                ("2: Same session", follow_up, session, [("calculate_total", 150000, 5)]),
                ("3: New session", follow_up, agent.create_session(), []),
            ]
            service_ids = []

            for title, question, current_session, expected_calls in cases:
                print(f"\n=== {title} ===")
                print("MAF Session ID:", current_session.session_id)
                print("Claude Session before:", current_session.service_session_id)
                print("User:", question)
                calls.clear()

                # Copilot Agent と同じ MAF の run() インターフェースを使用する。
                response = await agent.run(question, session=current_session)
                service_ids.append(current_session.service_session_id)

                print("Claude Session after:", current_session.service_session_id)
                print("Tool Calls:", calls)
                print("Response:", response.text)
                print("[TOOL CHECK]", "PASS" if calls == expected_calls else "FAIL")

            # SDK側のSession IDが同一Sessionで維持され、新規Sessionでは変わることを確認する。
            isolated = (all(service_ids) and service_ids[0] == service_ids[1]
                        and service_ids[0] != service_ids[2])
            print("\n[SESSION CHECK]", "PASS" if isolated else "FAIL")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
