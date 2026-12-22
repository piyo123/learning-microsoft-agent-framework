import asyncio
import json
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentResponse,
    AgentResponseUpdate,
    Message,
    tool,
)

from agent_framework.openai import OpenAIChatClient

from agent_framework.orchestrations import (
    GroupChatRequestSentEvent,
    MagenticBuilder,
    MagenticProgressLedger, # 完了判定、進捗の有無、ループの検知、次の担当Agent、次の指示、などを管理する"台帳"
)


# --------------------------------------------------
# 1. Product Data
# --------------------------------------------------

PRODUCTS = {
    "A001": {
        "name": "ノートPC",
        "stock": 12,
        "price": 150000,
    },
    "A002": {
        "name": "モニター",
        "stock": 20,
        "price": 35000,
    },
}


# --------------------------------------------------
# 2. Tools
# --------------------------------------------------

@tool
def get_stock(product_id: str) -> int:
    """Get the available stock quantity for a product."""

    stock = PRODUCTS[product_id]["stock"]

    print(
        f"[TOOL] get_stock({product_id}) = {stock}"
    )

    return stock


price_lookup_count = 0
PRICE_FAILURE_LIMIT = 6

@tool
def get_price(product_id: str) -> int | str:
    """Get the unit price of a product in Japanese yen."""

    global price_lookup_count

    price_lookup_count += 1

    print(
        f"[TOOL] get_price({product_id}) "
        f"Attempt: {price_lookup_count}"
    )

    if price_lookup_count <= PRICE_FAILURE_LIMIT:

        print("[TOOL ERROR] Price service unavailable")

        return "ERROR: Price service is temporarily unavailable."

    price = PRODUCTS[product_id]["price"]

    print(f"[TOOL SUCCESS] Price: {price:,}")

    return price


@tool
def calculate_total(
    unit_price: int,
    quantity: int,
) -> int:
    """Calculate the total price for a product quantity."""

    total = unit_price * quantity

    print(
        f"[TOOL] calculate_total("
        f"{unit_price:,}, {quantity})"
        f" = {total:,}"
    )

    return total


# --------------------------------------------------
# 3. Create Chat Client
# --------------------------------------------------

def create_chat_client():

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"], # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    return OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )


# --------------------------------------------------
# 4. Create Agents
# --------------------------------------------------

def create_agents():

    chat_client = create_chat_client()

    stock_agent = Agent(
        client=chat_client,
        name="StockAgent",
        description=(
            "Specialist in checking product availability "
            "and inventory quantities."
        ),
        instructions=(
            "You are an inventory specialist. "
            "Use get_stock to retrieve inventory data. "
            "Do not invent stock information. "
            "Product A001 is a laptop. "
            "Product A002 is a monitor. "
            "Respond in Japanese."
        ),
        tools=[get_stock],
        default_options={"store": False}, # Azure OpenAI Service ではなく Agent Framework 側で会話履歴を管理する
    )

    price_agent = Agent(
        client=chat_client,
        name="PriceAgent",
        description=(
            "Specialist in retrieving product unit prices."
        ),
        instructions=(
            "You are a pricing specialist. "
            "Use get_price to retrieve product prices. "
            "Do not invent price information. "
            "Product A001 is a laptop. "
            "Product A002 is a monitor. "
            "Call get_price at most once per product during each assigned turn. "
            "If the tool returns an error, do not retry within the same turn. "
            "Report the failure to the manager. "
            "Respond in Japanese."
        ),
        tools=[get_price],
        default_options={"store": False}, # Azure OpenAI Service ではなく Agent Framework 側で会話履歴を管理する
    )

    calculation_agent = Agent(
        client=chat_client,
        name="CalculationAgent",
        description=(
            "Specialist in calculating purchase costs "
            "and evaluating budget constraints."
        ),
        instructions=(
            "You are a calculation specialist. "
            "Use calculate_total for multiplication. "
            "Calculate purchase costs and evaluate budget constraints. "
            "Use only the supplied product information. "
            "Respond in Japanese."
        ),
        tools=[calculate_total],
        default_options={"store": False}, # Azure OpenAI Service ではなく Agent Framework 側で会話履歴を管理する
    )

    manager_agent = Agent(
        client=chat_client,
        name="MagenticManager",
        description=(
            "Manager responsible for coordinating "
            "product purchase analysis."
        ),
        instructions=(
            "Coordinate the specialist agents to complete the user's request accurately. "
            "Use verified inventory and price information. "
            "Ensure the final purchase plan satisfies all budget and inventory constraints. "
            "Provide the final answer in Japanese."
        ),
        default_options={"store": False}, # Azure OpenAI Service ではなく Agent Framework 側で会話履歴を管理する
    )

    return (
        stock_agent,
        price_agent,
        calculation_agent,
        manager_agent,
    )


# --------------------------------------------------
# 5. Build Magentic Workflow
# --------------------------------------------------

def create_workflow():

    (
        stock_agent,
        price_agent,
        calculation_agent,
        manager_agent,
    ) = create_agents()

    participants = [
        stock_agent,
        price_agent,
        calculation_agent,
    ]

    workflow = MagenticBuilder(
        participants=participants,                  # Manager が作業を依頼できる Agent
        manager_agent=manager_agent,                # 計画・進捗管理を行う Agent
        intermediate_output_from=participants,      # 途中の Agent 応答をイベントとして取得する対象
        max_round_count=15,                         # Orchestration のラウンド数の上限
        max_stall_count=1,                          # 再計画を判断する停滞回数の閾値
        max_reset_count=2,                          # 計画のリセット回数の上限
    ).build()

    return workflow


# --------------------------------------------------
# 6. Main
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    task = """
ノートPC（A001）を10台、
モニター（A002）を10台購入したいです。

以下の内容を確認してください。

1. 各商品の在庫
2. 各商品の単価
3. 購入金額の合計
4. 予算180万円以内で購入できるか

予算を超える場合は、
ノートPCの台数を10台に維持したまま、
モニターの台数を可能な限り多く購入できる
予算内のプランを提案してください。

【前提条件】
取得した単価は税込の最終支払単価です。
送料、手数料、数量割引はありません。

在庫と単価は必ず各AgentのToolから取得してください。
価格情報を取得できなかった場合は推測しないでください。

価格取得サービスが一時的に利用できない場合は、
実行計画を見直し、再取得を試みてください。

確認済みの価格情報とCalculationAgentのToolを用いて
購入プランを計算してください。

最終的な購入台数、合計金額、
予算の残額を示してください。
"""

    print("=== User Task ===")
    print(task)

    print("\n=== Start Magentic Workflow ===")

    final_response = None

    async for event in workflow.run(
        task,
        stream=True,
    ):

        # ------------------------------------------
        # Planning / Progress / Replanning
        # ------------------------------------------

        if event.type == "magentic_orchestrator":

            print(
                "\n=== Magentic Orchestrator Event ==="
            )

            print(
                f"Event Type: "
                f"{event.data.event_type.name}"
            )

            content = event.data.content

            if isinstance(content, Message):

                print(content.text)

            elif isinstance(
                content,
                MagenticProgressLedger,
            ):

                print(
                    json.dumps(
                        content.to_dict(),
                        indent=2,
                        ensure_ascii=False,
                    )
                )

        # ------------------------------------------
        # Agent Selection
        # ------------------------------------------

        elif event.type == "group_chat":

            if isinstance(
                event.data,
                GroupChatRequestSentEvent,
            ):

                print(
                    f"\n[AGENT SELECTED] "
                    f"Round: {event.data.round_index}"
                )

                print(
                    f"Agent: "
                    f"{event.data.participant_name}"
                )

        # ------------------------------------------
        # Completed Participant Response
        # ------------------------------------------

        elif event.type == "intermediate":

            if isinstance(
                event.data,
                AgentResponse,
            ):

                print(
                    "\n=== Intermediate Response ==="
                )

                for message in event.data.messages:

                    print(
                        f"[{message.author_name or message.role}]"
                    )

                    print(message.text)

        # ------------------------------------------
        # Final Manager Response
        # ------------------------------------------

        elif event.type == "output":

            # "The output of the Magentic workflow is an AgentResponse or AgentResponseUpdate, which contains the final message text."
            # https://github.com/microsoft/agent-framework/blob/main/python/samples/03-workflows/orchestrations/magentic.py
            if (
                event.executor_id == "magentic_orchestrator"
                and isinstance(
                    event.data,
                    (AgentResponse, AgentResponseUpdate),
                )
            ):

                final_response = event.data

    print("\n=== Final Workflow Output ===")

    if final_response is not None:

        print(final_response.text)

    else:

        print(
            "No completed AgentResponse was received."
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())