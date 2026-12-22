import asyncio
import os
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentExecutorResponse,
)
from agent_framework.openai import OpenAIChatClient
from agent_framework.orchestrations import ConcurrentBuilder


# --------------------------------------------------
# 1. Agent Factory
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

    # SalesAgent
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

    # RiskAgent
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

    # SummaryAgent
    summary_agent = Agent(
        client=chat_client,
        name="SummaryAgent",
        instructions=(
            "You are a business report assistant. "
            "Always respond in Japanese. "
            "You will receive analysis results from SalesAgent and RiskAgent. "
            "Combine both perspectives into one concise business report. "
            "Use the headings '販売面', 'リスク面' and '総合評価'. "
            "Avoid unnecessary repetition. "
            "Do not invent information."
        ),
    )

    return sales_agent, risk_agent, summary_agent


# --------------------------------------------------
# 2. Custom Aggregator Factory
# --------------------------------------------------

def create_aggregator(summary_agent: Agent):

    async def summarize_results(
        results: list[AgentExecutorResponse],
    ) -> str:

        print("\n[AGGREGATOR] Start")

        # Agentごとの回答を取得
        analyses = {
            result.executor_id: result.agent_response.text
            for result in results
        }

        print("\n=== Individual Agent Results ===")

        for agent_name, analysis in analyses.items():
            print(f"\n[{agent_name}]")
            print(analysis)

        # 必要な Agent の結果がそろっているか確認
        required_agents = {"SalesAgent", "RiskAgent"}

        if set(analyses) != required_agents:
            raise RuntimeError(
                "Unexpected agent results: "
                f"{list(analyses)}"
            )

        # SummaryAgent への入力
        summary_input = (
            "以下の2つの分析結果を統合してください。\n\n"
            "=== SalesAgent ===\n"
            f"{analyses['SalesAgent']}\n\n"
            "=== RiskAgent ===\n"
            f"{analyses['RiskAgent']}"
        )

        print("\n[SUMMARY] Start")

        # SummaryAgent で統合レポートを生成
        response = await summary_agent.run(
            summary_input
        )

        print("[SUMMARY] Completed")

        return response.text

    return summarize_results


# --------------------------------------------------
# 3. Build Workflow
# --------------------------------------------------

def create_workflow():

    sales_agent, risk_agent, summary_agent = (
        create_agents()
    )

    # Custom Aggregatorを作成
    summarize_results = create_aggregator(
        summary_agent
    )

    workflow = (
        ConcurrentBuilder(
            participants=[
                sales_agent,
                risk_agent,
            ],
        )

        # 既定の Aggregator を置き換える
        .with_aggregator(summarize_results)

        .build()
    )

    return workflow


# --------------------------------------------------
# 4. Run Workflow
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

    print("\n=== Final Report ===")

    outputs = result.get_outputs()

    for output in outputs:
        print(f"Type: {type(output).__name__}")
        print(output)

    print(f"\nWorkflow elapsed: {elapsed:.3f} sec")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())