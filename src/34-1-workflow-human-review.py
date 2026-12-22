import asyncio
import os
from dataclasses import dataclass

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentExecutorRequest,
    AgentExecutorResponse,
    Executor,
    Message,
    WorkflowBuilder,
    WorkflowContext,
    handler,
    response_handler,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Human Review Request
# --------------------------------------------------

@dataclass
class HumanReviewRequest:
    draft: str
    iteration: int


# --------------------------------------------------
# 2. Review Executor
# --------------------------------------------------

class ReviewExecutor(Executor):

    def __init__(self, writer_id: str):
        super().__init__(id="review")

        self.writer_id = writer_id
        self.iteration = 0

    # ----------------------------------------------
    # Receive Agent Response
    # ----------------------------------------------

    @handler
    async def review(
        self,
        response: AgentExecutorResponse,

        # WorkflowContext[T_Message, T_Output]
        #  T_Message: 次の Executor へ送信するメッセージ型(ctx.send_message() を使用)
        #  T_Output: Workflow の外部へ出力するデータ型 (ctx.yield_output() を使用)
        ctx: WorkflowContext[AgentExecutorRequest, str],
    ) -> None:

        self.iteration += 1

        draft = response.agent_response.text

        print(
            f"\n[REVIEW] Draft iteration: "
            f"{self.iteration}"
        )

        # 人間にレビューを要求
        await ctx.request_info(
            request_data=HumanReviewRequest(
                draft=draft,
                iteration=self.iteration,
            ),
            response_type=str,
        )

    # ----------------------------------------------
    # Receive Human Feedback
    # ----------------------------------------------

    @response_handler
    async def handle_feedback(
        self,
        original_request: HumanReviewRequest,
        feedback: str,
        ctx: WorkflowContext[AgentExecutorRequest, str],
    ) -> None:

        feedback = feedback.strip()

        print(f"\n[REVIEW] Human feedback: {feedback}")

        # ------------------------------------------
        # Approved
        # ------------------------------------------

        if feedback.lower() == "approve":

            print("[REVIEW] Approved")

            # 承認された文章を変更せず確定
            await ctx.yield_output(
                original_request.draft
            )

            return

        # ------------------------------------------
        # Revision Requested
        # ------------------------------------------

        print("[REVIEW] Revision requested")

        # 修正前の文章と人間の指示をAgentに渡す
        revision_prompt = (
            "以下の商品説明文を修正してください。\n\n"
            "=== 修正前の文章 ===\n"
            f"{original_request.draft}\n\n"
            "=== 人間からの修正指示 ===\n"
            f"{feedback}\n\n"
            "元の商品情報は変更しないでください。"
            "修正後の文章だけを出力してください。"
        )

        # WriterAgentへ再送信
        await ctx.send_message(
            AgentExecutorRequest(
                messages=[
                    Message(
                        "user",
                        contents=[revision_prompt],
                    )
                ],
                should_respond=True,
            ),
            target_id=self.writer_id,
        )


# --------------------------------------------------
# 3. Agent Factory
# --------------------------------------------------

def create_writer_agent() -> Agent:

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

    writer_agent = Agent(
        client=chat_client,
        name="WriterAgent",
        instructions=(
            "You are a professional product description writer. "
            "Always respond in Japanese. "
            "Create clear, concise, customer-friendly product descriptions. "
            "Include product ID, product name, stock quantity and price. "
            "Do not invent information. "
            "When a human reviewer provides feedback, revise the previous draft accordingly. "
            "Return only the complete product description."
        ),
    )

    return writer_agent


# --------------------------------------------------
# 4. Build Workflow
# --------------------------------------------------

def create_workflow():

    writer_agent = create_writer_agent()

    review_executor = ReviewExecutor(
        writer_id=writer_agent.name
    )

    workflow = (
        WorkflowBuilder(
            start_executor=writer_agent,
            output_from=[review_executor],
            max_iterations=20,
        )

        # WriterAgent → ReviewExecutor (WriteAgent から ReviewExecutor への承認依頼用 Edge)
        #   WorkflowBuilder に Agent を登録すると、Framework が内部的に AgentExecutor でラップし
        #   writer_agent が実行完了すると AgentExecutor が内部的に ctx.send_message() を実行する
        #
        #   "After the agent completes, the executor sends an AgentExecutorResponse downstream."
        #   https://learn.microsoft.com/agent-framework/workflows/advanced/agent-executor
        .add_edge(
            writer_agent,
            review_executor,
        )

        # ReviewExecutor → WriterAgent (Review Executor から WriterAgent への差し戻し用 Edge)
        # 人間からの修正指示があった場合のみ send_message() によって再実行する.
        # Edge を定義したからといって実行されるわけではない
        # 26-workflow-conditional-routing.py も参照。
        .add_edge(
            review_executor,
            writer_agent,
        )

        .build()
    )

    return workflow


# --------------------------------------------------
# 5. Process Events
# --------------------------------------------------

async def process_events(stream):

    pending_requests = []

    async for event in stream:

        if event.type == "request_info":

            print("\n[HITL] Human review requested")

            pending_requests.append(event)

        elif event.type == "output":

            print("\n=== Final Approved Document ===")
            print(event.data)

    return pending_requests


# --------------------------------------------------
# 6. Main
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

    # 最初の Workflow 実行
    stream = workflow.run(
        question,
        stream=True,
    )

    pending_requests = await process_events(stream)

    # ----------------------------------------------
    # Human Review Loop
    # ----------------------------------------------

    while pending_requests:

        responses = {}

        for event in pending_requests:

            request = event.data

            if not isinstance(
                request,
                HumanReviewRequest,
            ):
                raise TypeError(
                    "Unexpected human review request"
                )

            print("\n=== Human Review ===")
            print(f"Request ID: {event.request_id}")
            print(f"Iteration: {request.iteration}")

            print("\n--- Draft ---")
            print(request.draft)
            print("-------------")

            print(
                "\n承認する場合は approve、"
                "修正する場合は指示を入力してください。"
            )

            feedback = input(
                "Human feedback: "
            ).strip()

            # 空入力は承認として扱わない
            while not feedback:
                feedback = input(
                    "入力してください: "
                ).strip()

            responses[event.request_id] = feedback

        # ------------------------------------------
        # Resume Workflow
        # ------------------------------------------

        print("\n=== Resume Workflow ===")

        stream = workflow.run(
            responses=responses,
            stream=True,
        )

        pending_requests = await process_events(
            stream
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())