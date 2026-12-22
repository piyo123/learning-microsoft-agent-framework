import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, Message, tool
from agent_framework.openai import OpenAIChatClient


# 学習用の架空の在庫データ
STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}


# --------------------------------------------------
# 1. 承認不要のTool：在庫参照
# --------------------------------------------------

@tool(approval_mode="never_require")
def get_stock(product_id: str) -> dict:
    """Get the current stock for a product ID."""

    print(f"[TOOL] get_stock executed: {product_id}")

    product = STOCK.get(product_id)

    if product is None:
        return {"found": False, "product_id": product_id}

    return {
        "found": True,
        "product_id": product_id,
        **product,
    }


# --------------------------------------------------
# 2. 承認必須のTool：在庫変更
# --------------------------------------------------

@tool(approval_mode="always_require")
def update_stock(product_id: str, quantity: int) -> dict:
    """Update the stock quantity for a product ID."""

    print(
        f"[TOOL] update_stock executed: "
        f"{product_id} -> {quantity}"
    )

    product = STOCK.get(product_id)

    if product is None:
        return {"found": False, "product_id": product_id}

    if quantity < 0:
        return {
            "found": True,
            "updated": False,
            "message": "在庫数は0以上にしてください。",
        }

    product["quantity"] = quantity

    return {
        "found": True,
        "updated": True,
        "product_id": product_id,
        "quantity": quantity,
    }


# --------------------------------------------------
# 3. Agent Factory
# --------------------------------------------------

def create_agent() -> Agent:

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"], # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    return Agent(
        client=chat_client,
        name="StockApprovalAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock for stock inquiries. "
            "Use update_stock for requests to change stock. "
            "Never claim a stock update succeeded "
            "unless the tool confirms success. "
            "If approval is denied, explain that "
            "the stock was not changed."
        ),
        tools=[get_stock, update_stock],
    )


# --------------------------------------------------
# 4. 承認要求への対応
# --------------------------------------------------

async def run_with_approval(agent: Agent, question: str):

    # 承認前後で同一 Session を使用する
    session = agent.create_session()

    print(f"\nUser: {question}")

    result = await agent.run(
        question,
        session=session,
    )

    # Agent からの複数回の承認依頼に備えたループ
    #  ex. 1: 在庫変更 Tool の承認、2: 1 の承認後に発生する可能性のあるその他の承認（今回はない）
    while result.user_input_requests: 
        responses = []

        # 複数の Tool Call に備えたループ
        #  ex. 「商品A001の在庫を20台、B002の在庫を10台に変更してください」の場合、update_stock が2回呼ばれる
        for request in result.user_input_requests: 
            if request.function_call is None:
                raise RuntimeError(
                    "Unexpected non-tool user input request."
                )

            print("\n=== Approval Required ===")
            print(f"Tool: {request.function_call.name}")
            print(f"Arguments: {request.function_call.arguments}")

            print(f"Stock before approval: {STOCK}")

            # 人間がTool名と引数を確認して判断する
            answer = await asyncio.to_thread(
                input,
                "Approve this tool call? (y/n): ",
            )

            approved = answer.strip().lower() == "y"

            print(
                f"[APPROVAL] "
                f"{'Approved' if approved else 'Rejected'}"
            )

            responses.append(
                request.to_function_approval_response(
                    approved=approved
                )
            )

        # 同一 Session に承認・拒否の回答を渡す
        result = await agent.run(
            Message(role="user", contents=responses),
            session=session,
        )

    print("\n=== Agent Response ===")
    print(result.text)


# --------------------------------------------------
# 5. Main
# --------------------------------------------------

async def main():
    agent = create_agent()

    print("=== Initial Stock ===")
    print(STOCK)

    # Case 1: 参照は承認不要
    print("\n" + "=" * 60)
    print("Case 1: Read stock")

    await run_with_approval(
        agent,
        "商品A001の在庫数を教えてください。",
    )

    # Case 2: 変更は承認必須
    print("\n" + "=" * 60)
    print("Case 2: Update stock")

    await run_with_approval(
        agent,
        "商品A001の在庫数を20に変更してください。",
    )

    print("\n=== Final Stock ===")
    print(STOCK)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
