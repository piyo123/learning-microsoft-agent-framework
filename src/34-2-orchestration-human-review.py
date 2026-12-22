# reference: https://github.com/microsoft/agent-framework/blob/main/python/samples/03-workflows/human-in-the-loop/sequential_request_info.py

import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentResponse,
    AgentExecutorResponse,
    Message,
)

from agent_framework.openai import OpenAIChatClient

from agent_framework.orchestrations import (
    SequentialBuilder,
    AgentRequestInfoResponse,
)


# --------------------------------------------------
# 1. Create Writer Agent
# --------------------------------------------------

def create_writer_agent():

    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"], # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    writer_agent = Agent(
        client=chat_client,
        name="WriterAgent",
        instructions=(
            "You are a professional product description writer. "
            "Always respond in Japanese. "
            "Create a concise, customer-friendly product description. "
            "Include product ID, name, stock quantity, and price. "
            "Do not invent information. "
            "Return only the product description."
        ),
    )

    return writer_agent


# --------------------------------------------------
# 2. Build Workflow
# --------------------------------------------------

def create_workflow():

    writer_agent = create_writer_agent()

    workflow = (
        SequentialBuilder(
            participants=[writer_agent]
        )

        # WriterAgent の実行後に人間の入力を要求
        .with_request_info(
            agents=["WriterAgent"]
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 3. Process Events
# --------------------------------------------------

async def process_events(stream):

    responses = {}

    async for event in stream:

        # ------------------------------------------
        # Human Review
        # ------------------------------------------

        if event.type == "request_info":

            request = event.data

            if not isinstance(request, AgentExecutorResponse):
                raise TypeError(f"Unexpected request type: {type(request)}")

            print("\n=== Human Review ===")
            print(f"Request ID: {event.request_id}")
            print(f"Agent: {request.executor_id}")

            print("\n--- Draft ---")
            print(request.agent_response.text)
            print("-------------")

            print(
                "\n承認する場合は approve、"
                "修正する場合は指示を入力してください。"
            )

            feedback = input(
                "Human feedback: "
            ).strip()

            while not feedback:

                feedback = input(
                    "入力してください: "
                ).strip()

            # --------------------------------------
            # Approve
            # --------------------------------------

            if feedback.lower() == "approve":

                print("[HITL] Approved")

                response = AgentRequestInfoResponse.approve()

            # --------------------------------------
            # Revision Feedback
            # --------------------------------------

            else:

                print("[HITL] Feedback submitted")
                response = AgentRequestInfoResponse.from_strings([feedback])

            responses[event.request_id] = response

        # ------------------------------------------
        # Workflow Output
        # ------------------------------------------

        elif event.type == "output":

            if isinstance(event.data, AgentResponse):

                print("\n=== Final Workflow Output ===")

                for message in event.data.messages:
                    print(f"[{message.author_name or message.role}]")
                    print(message.text)

    return responses if responses else None


# --------------------------------------------------
# 4. Main
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    question = """
以下の商品情報から顧客向けの説明文を作成してください。

商品ID: A001
商品名: ノートPC
在庫数: 12台
価格: 150,000円

簡潔で分かりやすい文章にしてください。
"""

    print("=== User Input ===")
    print(question)

    # ----------------------------------------------
    # Start Workflow
    # ----------------------------------------------

    print("\n=== Start Workflow ===")

    stream = workflow.run(
        question,
        stream=True,
    )

    pending_responses = await process_events(stream)

    # ----------------------------------------------
    # Resume Workflow (Loop until getting approved)
    # ----------------------------------------------

    while pending_responses is not None:

        print("\n=== Resume Workflow ===")

        stream = workflow.run(
            responses=pending_responses,
            stream=True,
        )

        pending_responses = await process_events(stream)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())