# 2026-12-30 時点の Microsoft Agent Framework Python SDK は、最新の 1.29.0 でも Microsoft Copilot Harness を提供する `microsoft-copilot-sdk` に対応していないため
# Microsoft Copilot Harness の前身である GitHub Copilot Harness を使用して検証する。(`github-copilot-sdk` == '1.0.16')
# agent-framework-core == 1.26.0 を使用する。

import asyncio
import os
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv

from agent_framework import tool
from agent_framework.github import GitHubCopilotAgent, GitHubCopilotOptions
from copilot import CopilotClient
from copilot.generated.rpc import (
    PermissionDecisionApproveOnce,
    PermissionDecisionUserNotAvailable,
)
from copilot.session_events import PermissionRequestCustomTool


TOOL_CALLS = []
TOOL_NAMES = ["get_stock", "get_price", "calculate_total"]


@tool(approval_mode="never_require")
def get_stock(product_id: str) -> int | None:
    """Get the stock quantity for a product ID."""
    result = {"A001": 12, "A002": 20}.get(product_id)
    TOOL_CALLS.append("get_stock")
    print(f"[TOOL] get_stock({product_id}) = {result}")
    return result


@tool(approval_mode="never_require")
def get_price(product_id: str) -> int | None:
    """Get the unit price in JPY for a product ID."""
    result = {"A001": 150000, "A002": 35000}.get(product_id)
    TOOL_CALLS.append("get_price")
    print(f"[TOOL] get_price({product_id}) = {result}")
    return result


@tool(approval_mode="never_require")
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    if unit_price < 0 or quantity <= 0:
        raise ValueError("Invalid unit price or quantity")
    result = unit_price * quantity
    TOOL_CALLS.append("calculate_total")
    print(f"[TOOL] calculate_total({unit_price}, {quantity}) = {result}")
    return result


def approve_demo_tools(request, context):
    # 許可要求が発生しても、登録済みの副作用のない業務Toolだけを許可する。
    if isinstance(request, PermissionRequestCustomTool) and request.tool_name in TOOL_NAMES:
        return PermissionDecisionApproveOnce()
    print("[PERMISSION DENIED]", request.kind)
    return PermissionDecisionUserNotAvailable()


async def main() -> None:
    print("agent-framework-core:", version("agent-framework-core"))
    print("agent-framework-github-copilot:", version("agent-framework-github-copilot"))
    print("github-copilot-sdk:", version("github-copilot-sdk"))

    # 実験専用の作業領域と Copilot の状態保存先を用意する。
    with TemporaryDirectory(prefix="maf-copilot-") as temp:
        root = Path(temp)
        work = root / "work"
        home = root / "copilot-data"
        work.mkdir()
        home.mkdir()

        # OpenAI SDK の代わりに Copilot SDK のクライアントを使用する。
        # empty モードでは既定の CLI 機能を抑え、必要な Tool だけを公開する。
        async with CopilotClient(
            mode="empty",
            base_directory=str(home),
            working_directory=str(work),
            use_logged_in_user=False,
        ) as copilot_client:
            
            print("Copilot Runtime:", (await copilot_client.get_status()).version)

            # BYOKにより、従来と同じ Azure OpenAI Responses API へ接続する。(ハーネスのみの比較のため)
            async with GitHubCopilotAgent(
                client=copilot_client,
                name="PurchaseAgent",
                instructions="""
                    You are a purchase information agent.
                    Use get_stock and get_price to obtain requested product information.
                    Use calculate_total for all requested totals.
                    Use only verified tool results or provided information.
                    If a product or price is unknown, ask for clarification.
                    Never place orders or reserve inventory. Answer in Japanese.
                """,
                tools=[get_stock, get_price, calculate_total],
                default_options=GitHubCopilotOptions(
                    model="gpt-6.1-sol",
                    provider={
                        "type": "openai",
                        "wire_api": "responses",
                        "base_url": os.environ["AZURE_OPENAI_ENDPOINT"],
                        "api_key": os.environ["AZURE_OPENAI_API_KEY"],
                    },
                    available_tools=[f"custom:{name}" for name in TOOL_NAMES],
                    enable_config_discovery=False,
                    working_directory=str(work),
                    on_permission_request=approve_demo_tools,
                    timeout=120,
                ),
            ) as agent:
                
                session = agent.create_session()

                follow_up = (
                    "先ほどの商品を5台購入する場合の合計金額をcalculate_totalで確認してください。"
                    "単価は再取得せず、既知の値を使用してください。単価が不明なら確認してください。"
                )

                cases = [
                    (
                        "1: Initial request",
                        "商品A001を10台購入したいです。get_stockとget_priceで在庫数と単価を確認し、"
                        "calculate_totalで合計金額を計算してください。",
                        session,
                    ),
                    ("2: Same session", follow_up, session),
                    ("3: New session", follow_up, agent.create_session()),
                ]

                print("Agent Type:", type(agent).__name__)
                for title, question, current_session in cases:
                    print(f"\n=== {title} ===")
                    print("MAF Session ID:", current_session.session_id)
                    print("Copilot Session before:", current_session.service_session_id)
                    print("User:", question)
                    TOOL_CALLS.clear()

                    # これまでの MAF Agent と同じ run() インターフェースを利用する。
                    response = await agent.run(question, session=current_session)

                    print("Copilot Session after:", current_session.service_session_id)
                    print("Response Type:", type(response).__name__)
                    print("Tool Calls:", TOOL_CALLS)
                    print("[FINAL RESPONSE]")
                    print(response.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
