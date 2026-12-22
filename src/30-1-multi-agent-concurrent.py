import asyncio
import os
import time
from typing import Never

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentExecutorResponse,
    WorkflowBuilder,
    WorkflowContext,
    executor,
)
from agent_framework.openai import OpenAIChatClient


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

    # 販売面を分析する Agent
    sales_agent = Agent(
        client=chat_client,
        name="SalesAgent",
        instructions=(
            "You are a sales advisor. "
            "Always respond in Japanese. "
            "Analyze the provided product information from only a sales perspective. "
            "Do not provide a risk analysis. "
            "Identify useful selling points and information that should be communicated to customers. "
            "Use only the provided facts. "
            "Do not invent product features or demand. "
            "Keep the analysis concise."
        ),
    )

    # リスク面を分析する Agent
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

    # 両方の分析結果を統合する Agent
    summary_agent = Agent(
        client=chat_client,
        name="SummaryAgent",
        instructions=(
            "You are a business report assistant. "
            "Always respond in Japanese. "
            "You will receive analysis results from SalesAgent and RiskAgent. "
            "Combine both perspectives into one concise business report. "
            "Use the headings '販売面' and 'リスク面' and '総合評価'. "
            "Preserve important factual distinctions. "
            "Do not invent information."
        ),
    )

    return sales_agent, risk_agent, summary_agent


# --------------------------------------------------
# 2. Executor: Dispatch
# --------------------------------------------------

@executor(id="dispatch")
async def dispatch(
    product_info: str,
    ctx: WorkflowContext[str],
) -> None:

    print("[DISPATCH] Sending product information")

    await ctx.send_message(product_info)


# --------------------------------------------------
# 3. Aggregator Factory
# --------------------------------------------------

def create_aggregator(summary_agent: Agent):

    @executor(id="aggregate")
    async def aggregate(
        results: list[AgentExecutorResponse],
        ctx: WorkflowContext[Never, str],
    ) -> None:

        print("\n[AGGREGATE] Both agents completed")

        # Agent ごとの分析結果を取得する。
        # 結果の到着順序には依存しない。
        analyses = {
            result.executor_id: result.agent_response.text
            for result in results
        }

        print("\n=== Individual Agent Results ===")

        for agent_name, analysis in analyses.items():
            print(f"\n[{agent_name}]")
            print(analysis)

        # 必要な Agent の結果がそろっているか確認する。
        required_agents = {"SalesAgent", "RiskAgent"}

        if set(analyses) != required_agents:
            raise RuntimeError(
                "Unexpected agent results: "
                f"{list(analyses)}"
            )

        # SummaryAgent へ渡すプロンプトを構築
        summary_input = (
            "次の2つの分析結果を統合してください。\n\n"
            "=== SalesAgent ===\n"
            f"{analyses['SalesAgent']}\n\n"
            "=== RiskAgent ===\n"
            f"{analyses['RiskAgent']}"
        )

        print("\n[SUMMARY] Start")

        # 集約した結果を SummaryAgent で処理する
        # 本プログラムの学習対象を Agent の並行実行と結果の集約に絞るため Summary Agent を Aggregate Executor から呼び出す
        summary_result = await summary_agent.run(
            summary_input
        )

        print("[SUMMARY] Completed")

        # Workflow 全体の最終出力
        await ctx.yield_output(summary_result.text)

    return aggregate


# --------------------------------------------------
# 4. Build Workflow
# --------------------------------------------------

def create_workflow():

    sales_agent, risk_agent, summary_agent = (
        create_agents()
    )

    aggregate = create_aggregator(summary_agent)

    workflow = (
        WorkflowBuilder(
            start_executor=dispatch,
            output_from=[aggregate],
        )

        # Fan-out:
        # 同じ商品情報を2つのAgentへ送信する
        .add_fan_out_edges(
            dispatch,
            [sales_agent, risk_agent],
        )

        # Fan-in:
        # 両Agentの結果がそろってから集約する
        .add_fan_in_edges(
            [sales_agent, risk_agent],
            aggregate,
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 5. Run Workflow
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

    for output in result.get_outputs():
        print(output)

    print(f"\nWorkflow elapsed: {elapsed:.3f} sec")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())