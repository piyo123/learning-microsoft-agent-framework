import asyncio
import os

from typing import Annotated

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, AgentResponse, tool
from agent_framework.openai import OpenAIChatClient
from agent_framework.orchestrations import (
    HandoffAgentUserRequest,
    HandoffBuilder,
)


# --------------------------------------------------
# 1. Mock Database
# --------------------------------------------------

STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}

PRICES = {
    "A001": 150000,
    "B002": 35000,
}


# --------------------------------------------------
# 2. Function Tools
# --------------------------------------------------

@tool
def get_stock(
    product_id: Annotated[str, "Product ID"],
) -> str:

    product = STOCK.get(product_id)

    if product is None:
        return f"商品{product_id}は登録されていません。"

    return (
        f"商品{product_id}（{product['name']}）の"
        f"在庫は{product['quantity']}台です。"
    )


@tool
def get_price(
    product_id: Annotated[str, "Product ID"],
) -> str:

    price = PRICES.get(product_id)

    if price is None:
        return f"商品{product_id}は登録されていません。"

    return f"商品{product_id}の価格は{price:,}円です。"


# --------------------------------------------------
# 3. Agent Factory
# --------------------------------------------------

def create_agents() -> tuple[Agent, Agent, Agent]:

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

    # 問い合わせを分類するAgent
    triage_agent = Agent(
        client=chat_client,
        name="TriageAgent",
        description="Routes customer inquiries to specialists.",
        # Tool Call(としての Agent 実行) は agent.run() が完了するまでに複数回 AI モデル を呼び出す場合がある。
        # Handoff ではこの Tool Call の途中で処理が引き継がれるため、
        # AI モデル 呼び出しごとに会話履歴を保存し、履歴の整合性を維持する。
        # "Tool-calling runs can make multiple model calls before a single agent.run() completes."
        # Handoff may interrupt tool execution, so persist conversation history
        # after each service call to keep local and service state consistent.
        require_per_service_call_history_persistence=True, 
        instructions=(
            "You are a customer support triage agent. "
            "Always respond in Japanese. "
            "You must route stock inquiries to StockAgent and price inquiries to PriceAgent. "
            "Use the available handoff tools to transfer control to the appropriate specialist. "
            "Do not answer stock or price questions yourself."
        ),
    )

    # 在庫担当Agent
    stock_agent = Agent(
        client=chat_client,
        name="StockAgent",
        description="Handles product stock inquiries.",
        require_per_service_call_history_persistence=True,
        instructions=(
            "You are a stock information specialist. "
            "Always respond in Japanese. "
            "Use the get_stock tool to answer stock questions. "
            "Do not invent stock quantities. "
            "Keep your answer concise."
        ),
        tools=[get_stock],
    )

    # 価格担当Agent
    price_agent = Agent(
        client=chat_client,
        name="PriceAgent",
        description="Handles product price inquiries.",
        require_per_service_call_history_persistence=True,
        instructions=(
            "You are a pricing information specialist. "
            "Always respond in Japanese. "
            "Use the get_price tool to answer price questions. "
            "Do not invent prices. "
            "Keep your answer concise."
        ),
        tools=[get_price],
    )

    return triage_agent, stock_agent, price_agent


# --------------------------------------------------
# 4. Build Workflow
# --------------------------------------------------

def create_workflow():

    triage_agent, stock_agent, price_agent = (
        create_agents()
    )

    workflow = (
        HandoffBuilder(
            name="product_support_handoff",
            participants=[
                triage_agent,
                stock_agent,
                price_agent,
            ],
        )

        .with_start_agent(triage_agent)

        # TriageAgent からの Handoff 先を制限
        .add_handoff(
            triage_agent,
            [stock_agent, price_agent],
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 5. Run Workflow
# --------------------------------------------------

async def run_test(question: str):

    # テストごとに独立した Workflow を使用
    workflow = create_workflow()

    print("\n" + "=" * 60)
    print(f"User: {question}")

    pending_requests = []

    # Handoff をイベントとして観察する
    async for event in workflow.run(
        question,
        stream=True,
    ):

        if event.type == "handoff_sent":

            print(
                f"\n[HANDOFF] "
                f"{event.data.source} "
                f"-> {event.data.target}"
            )

        elif event.type == "request_info":

            if isinstance(event.data, HandoffAgentUserRequest):

                print(f"\n[RESPONSE] {event.source_executor_id}")

                for message in event.data.agent_response.messages:

                    if message.text:
                        speaker = message.author_name or message.role
                        print(f"[MESSAGE AUTHOR] {speaker}")
                        print(message.text)

                pending_requests.append(event)

    # 今回は1回の質問と回答で終了する。
    # 続けて対話する方法は次回以降に扱う。
    if pending_requests:

        responses = {
            request.request_id:
                HandoffAgentUserRequest.terminate()

            for request in pending_requests
        }

        async for event in workflow.run(
            responses=responses,
            stream=True,
        ):

            if event.type == "status":
                print(
                    f"[WORKFLOW] {event.state}"
                )


# --------------------------------------------------
# 6. Main
# --------------------------------------------------

async def main():

    await run_test(
        "商品A001の在庫は何台ありますか？"
    )

    await run_test(
        "商品B002の価格はいくらですか？"
    )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())