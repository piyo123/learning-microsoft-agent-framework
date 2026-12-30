import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    AgentModeProvider,
    AgentSession,
    ChatContext,
    ChatMiddleware,
    FileSystemAgentFileStore,
    create_harness_agent,
    get_agent_mode,
    set_agent_mode,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# 学習用に、業務 Tool が実際に実行されたことを記録する。
business_calls: list[str] = []


@tool
def get_stock(product_id: str) -> int | None:
    """Get the stock quantity for a product ID."""
    quantity = {"A001": 12, "A002": 20}.get(product_id)
    business_calls.append("get_stock")
    print(f"[TOOL] get_stock({product_id}) = {quantity}")
    return quantity


@tool
def get_price(product_id: str) -> int | None:
    """Get the unit price in JPY for a product ID."""
    price = {"A001": 150000, "A002": 35000}.get(product_id)
    business_calls.append("get_price")
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


@tool
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total price in JPY."""
    if unit_price < 0 or quantity <= 0:
        raise ValueError("Invalid unit price or quantity")

    total = unit_price * quantity
    business_calls.append("calculate_total")
    print(f"[TOOL] calculate_total({unit_price}, {quantity}) = {total}")
    return total


BUSINESS_TOOLS = [get_stock, get_price, calculate_total]
BUSINESS_TOOL_NAMES = {business_tool.name for business_tool in BUSINESS_TOOLS}


class ChatLogger(ChatMiddleware):
    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        
        options = context.options or {}
        available = {t.name for t in (options.get("tools") or [])}
        print("[CHAT] Business Tools:", sorted(available & BUSINESS_TOOL_NAMES))

        # Mode 変更時に Framework が追加する通知を観察する。
        for message in context.messages:
            if (message.text or "").startswith("[Mode changed:"):
                print("[MODE NOTIFICATION]", message.text)

        await call_next()

        for message in context.result.messages:
            for content in message.contents:
                if content.type == "function_call":
                    print(f"[CALL] {content.name}")


def show_state(session: AgentSession) -> list[dict]:
    print("Mode:", get_agent_mode(session))
    todos = session.state.get("todo", {}).get("items", [])
    for item in todos:
        print(f"  [TODO] #{item['id']} {item['title']} | complete={item['is_complete']}")
    print("Business Tool Executions:", len(business_calls))
    return todos


async def main(memory_dir: Path) -> None:
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        agent = create_harness_agent(
            client=chat_client,
            name="PurchaseAgent",
            agent_instructions="""
                You are a purchase information agent.
                In plan mode, create the requested todos and present the plan only.
                In execute mode, use the existing todos and mark each complete
                after its corresponding work succeeds.
                Use only confirmed tool results. Do not guess missing values.
                Do not place orders or reserve inventory.
                Answer in Japanese.
            """,

            # mode_setを公開せず、モード変更の判断をApplicationに委ねる。
            mode_provider=AgentModeProvider(default_mode="plan", expose_mode_set=False),

            file_memory_store=FileSystemAgentFileStore(memory_dir),
            disable_web_search=True,
            middleware=[ChatLogger()],
            default_options={"store": False},
        )

        session = agent.create_session()
        print("Session ID:", session.session_id)
        print("\n=== Stage 1: PLAN ===")

        # 計画段階では業務 Tool を Agent に渡さない。
        response = await agent.run(
            "商品A001を10台購入するため、在庫確認、単価取得、合計金額計算の"
            "3件のTodoを登録してください。まだ業務処理は行わず、計画だけを提示し、"
            "人間の承認を待ってください。",
            session=session,
        )
        print(response.text)
        todos = show_state(session)

        plan_ready = (
            get_agent_mode(session) == "plan"
            and len(todos) == 3
            and all(not item["is_complete"] for item in todos)
            and not business_calls
            and not response.user_input_requests
        )
        print("[PLAN CHECK]", "PASS" if plan_ready else "FAIL")
        if not plan_ready:
            print("[STOP] Expected three open todos and no business execution.")
            return

        print("\n=== Human Approval ===")
        if input("Approve plan? (y/n): ").strip().lower() != "y":
            print("[NOT APPROVED] Execution was not started.")
            show_state(session)
            return

        # 人間の承認後に Application が同じ Session の Mode を変更する。
        set_agent_mode(session, "execute")

        print("\n=== Stage 2: EXECUTE ===")
        print("Session ID:", session.session_id)
        print("Mode before run:", get_agent_mode(session))

        # 業務 Tool は承認後の run にのみ追加する。
        response = await agent.run(
            "計画を承認しました。登録済みの3件を順番に実行してください。"
            "get_stockとget_priceの取得結果を使い、calculate_totalで10台分の"
            "合計金額を計算してください。各Toolは1回ずつ使用し、"
            "成功したTodoを完了にしてください。新規Todoは登録しないでください。",
            session=session,
            tools=BUSINESS_TOOLS,
        )

        print(response.text)
        todos = show_state(session)
        
        passed = (
            get_agent_mode(session) == "execute"
            and len(todos) == 3
            and all(item["is_complete"] for item in todos)
            and sorted(business_calls) == sorted(BUSINESS_TOOL_NAMES)
            and not response.user_input_requests
        )

        print("[EXECUTE CHECK]", "PASS" if passed else "FAIL")


if __name__ == "__main__":
    load_dotenv()
    # 計画のファイルは実験用の一時 Memory Store に限定する。
    with TemporaryDirectory(prefix="57-2-2-memory-") as memory_dir:
        asyncio.run(main(Path(memory_dir)))
