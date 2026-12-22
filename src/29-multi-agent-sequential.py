import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    WorkflowBuilder,
)
from agent_framework.openai import OpenAIChatClient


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

    # ----------------------------------------------
    # Writer Agent
    # ----------------------------------------------

    writer_agent = Agent(
        client=chat_client,
        name="WriterAgent",
        instructions=(
            "You are a professional product description writer. "
            "Always respond in Japanese. "
            "Create a short, clear, customer-friendly product description from the provided facts. "
            "Include the product ID, name, stock quantity and price. "
            "Do not invent information. "
            "Return only the product description."
        ),
    )

    # ----------------------------------------------
    # Reviewer Agent
    # ----------------------------------------------

    reviewer_agent = Agent(
        client=chat_client,
        name="ReviewerAgent",
        instructions=(
            "You are a professional content reviewer. "
            "Always respond in Japanese. "
            "Review the product description written by WriterAgent. "
            "Compare it with the original product facts. "
            "Check the following points: "
            " 1. Factual accuracy. "
            " 2. Clarity and readability. "
            " 3. Missing or unnecessary information. "
            "Provide a short review with the headings "
            "'評価' and '改善点'. "
            "Do not rewrite the description. "
            "Do not invent information."
        ),
    )

    return writer_agent, reviewer_agent


# --------------------------------------------------
# 2. Build Workflow
# --------------------------------------------------

def create_workflow():

    writer_agent, reviewer_agent = create_agents()

    workflow = (
        WorkflowBuilder(
            start_executor=writer_agent
        )

        # WriterAgent の応答を ReviewerAgentへ渡す
        #   WorkflowBuilder に Agent を登録すると、Framework が内部的に AgentExecutor でラップし
        #   writer_agent が実行完了すると AgentExecutor が内部的に ctx.send_message() を実行する
        #
        #   "After the agent completes, the executor sends an AgentExecutorResponse downstream."
        #   https://learn.microsoft.com/agent-framework/workflows/advanced/agent-executor
        .add_edge(
            writer_agent,
            reviewer_agent,
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 3. Run Workflow
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    question = """
以下の商品情報から顧客向けの説明文を作成してください。

商品ID: A001
商品名: ノートPC
在庫数: 12台
価格: 150,000円
"""

    print("=== User Input ===")
    print(question)

    result = await workflow.run(question)

    print("\n=== Workflow Output ===")

    for output in result.get_outputs():
        print(f"Type: {type(output).__name__}")
        print(output.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())