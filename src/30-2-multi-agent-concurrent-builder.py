import asyncio
import os
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, AgentResponse
from agent_framework.openai import OpenAIChatClient
from agent_framework.orchestrations import ConcurrentBuilder


# --------------------------------------------------
# 1. Agent Factory
# --------------------------------------------------

def create_agents() -> tuple[Agent, Agent]:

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

    # 販売面を担当するAgent
    sales_agent = Agent(
        client=chat_client,
        name="SalesAgent",
        instructions=(
            "You are a sales advisor. "
            "Always respond in Japanese. "
            "Analyze only the sales perspective. "
            "Do not provide a risk analysis. "
            "Explain how the provided product facts can be communicated to customers. "
            "Do not invent product features or demand. "
            "Keep the analysis concise."
        ),
    )

    # リスク面を担当するAgent
    risk_agent = Agent(
        client=chat_client,
        name="RiskAgent",
        instructions=(
            "You are a business risk analyst. "
            "Always respond in Japanese. "
            "Analyze the provided product information from a sales risk perspective. "
            "Identify missing information and potential risks. "
            "Distinguish confirmed facts from uncertainties. "
            "Do not invent facts. "
            "Keep the analysis concise."
        ),
    )

    return sales_agent, risk_agent


# --------------------------------------------------
# 2. Build Workflow
# --------------------------------------------------

def create_workflow():

    sales_agent, risk_agent = create_agents()

    workflow = ConcurrentBuilder(
        participants=[
            sales_agent,
            risk_agent,
        ],
    ).build()

    # 既定の Aggregator は、各 Agent の結果をまとめた1つの AgentResponse を返す。（単純に結合するだけ）
    # "The default aggregator produces a single AgentResponse containing one assistant message per participant"
    # https://learn.microsoft.com/en-us/agent-framework/workflows/orchestrations/concurrent?pivots=programming-language-python
    # Custom Aggregator は 30-3 を参照。

    return workflow


# --------------------------------------------------
# 3. Run Workflow
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    product_info = """
以下の商品について、販売面とリスク面から分析してください。

商品ID: A001
商品名: ノートPC
在庫数: 12台
価格: 150,000円
"""

    print("=== User Input ===")
    print(product_info)

    start = time.perf_counter()

    result = await workflow.run(product_info)

    elapsed = time.perf_counter() - start

    print("\n=== Workflow Output ===")

    outputs = result.get_outputs()

    for output in outputs:

        print(f"\nType: {type(output).__name__}")

        if isinstance(output, AgentResponse):

            print(
                f"Number of messages: "
                f"{len(output.messages)}"
            )

            for message in output.messages:

                agent_name = (
                    message.author_name or "assistant"
                )

                print(f"\n[{agent_name}]")
                print(message.text)

        else:
            print(output)

    print(
        f"\nWorkflow elapsed: {elapsed:.3f} sec"
    )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())