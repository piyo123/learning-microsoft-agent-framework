import asyncio
import os
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, AgentResponse
from agent_framework.openai import OpenAIChatClient
from agent_framework.orchestrations import (
    GroupChatBuilder,
    GroupChatState,
)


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
    # WriterAgent
    # ----------------------------------------------

    writer_agent = Agent(
        client=chat_client,
        name="WriterAgent",
        description="Creates and revises product descriptions.",
        instructions=(
            "You are a professional product description writer. "
            "Always respond in Japanese. "
            "Create a clear, concise, customer-friendly product description using the provided facts. "
            "Include product ID, name, stock quantity and price. "
            "Do not invent information. "
            "If ReviewerAgent provides feedback, revise your previous description accordingly. "
            "Return the complete revised description, not just the changes."
        ),
    )

    # ----------------------------------------------
    # ReviewerAgent
    # ----------------------------------------------

    reviewer_agent = Agent(
        client=chat_client,
        name="ReviewerAgent",
        description="Reviews product descriptions.",
        instructions=(
            "You are a professional content reviewer. "
            "Always respond in Japanese. "
            "Review the latest product description written by WriterAgent. "
            "Check factual accuracy, clarity, readability and unnecessary repetition. "
            "Compare the description with the original product facts. "
            "Identify concrete improvements. "
            "Do not rewrite the description yourself. "
            "Do not invent information. "
            "Keep your feedback concise."
        ),
    )

    return writer_agent, reviewer_agent


# --------------------------------------------------
# 2. Speaker Selection
# --------------------------------------------------

def select_next_speaker(
    state: GroupChatState,
) -> str:

    # WriterAgent と ReviewerAgent を交互に選択
    participant_names = list(
        state.participants.keys()
    )

    next_speaker = participant_names[
        state.current_round % len(participant_names)
    ]

    print(
        f"[SELECTOR] "
        f"Round {state.current_round}: "
        f"{next_speaker}"
    )

    return next_speaker


# --------------------------------------------------
# 3. Termination Condition
# --------------------------------------------------

def should_terminate(conversation) -> bool:

    # 初稿 → レビュー → 修正版 の3発言で終了
    assistant_messages = [
        message
        for message in conversation
        if message.role == "assistant"
    ]

    return len(assistant_messages) >= 3


# --------------------------------------------------
# 4. Build Workflow
# --------------------------------------------------

def create_workflow():

    writer_agent, reviewer_agent = create_agents()

    workflow = GroupChatBuilder(
        participants=[
            writer_agent,
            reviewer_agent,
        ],

        # 次に発言するAgentをPython関数で決定
        selection_func=select_next_speaker,

        # 終了条件
        termination_condition=should_terminate,

        # 各Agentの発言をWorkflowの中間出力として表示する
        # "By default, only the orchestrator's final output surfaces as a workflow 'output' (terminal) event."
        # "Pass intermediate_output_from with the participants you want to designate as intermediate sources"
        # https://learn.microsoft.com/en-us/agent-framework/workflows/orchestrations/group-chat
        intermediate_output_from=[
            writer_agent,
            reviewer_agent,
        ],

    ).build()

    return workflow


# --------------------------------------------------
# 5. Run Workflow
# --------------------------------------------------

async def main():

    workflow = create_workflow()

    question = """
以下の商品について、顧客向けの説明文を作成してください。

商品ID: A001
商品名: ノートPC
在庫数: 12台
価格: 150,000円

簡潔で分かりやすい文章にしてください。
"""

    print("=== User Input ===")
    print(question)

    print("\n=== Group Chat Output ===")

    start = time.perf_counter()

    # Workflowを実行
    result = await workflow.run(question)

    elapsed = time.perf_counter() - start

    print("\n=== Group Chat Output ===")

    # 各 Agent の中間出力を取得
    for output in result.get_intermediate_outputs():

        print(f"\nType: {type(output).__name__}")

        if isinstance(output, AgentResponse):

            for message in output.messages:

                if message.text:

                    speaker = (
                        message.author_name
                        or message.role
                    )

                    print(f"\n[{speaker}]")
                    print(message.text)

        else:
            print(output)

    print("\n=== Workflow Terminal Output ===")

    for output in result.get_outputs():
        print(output.text)

    print(f"\nWorkflow elapsed: {elapsed:.3f} sec")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())