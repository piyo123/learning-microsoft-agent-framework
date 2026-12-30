import asyncio
import os
from collections import Counter

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, AgentResponse, AgentResponseUpdate, tool
from agent_framework.openai import OpenAIChatClient
from agent_framework.orchestrations import SequentialBuilder


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    price = {"A001": 150000, "A002": 35000}[product_id]
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


async def main():
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        price_agent = Agent(
            client=chat_client,
            name="PriceAgent",
            instructions="get_priceで商品単価を1回取得し、日本語で報告してください。",
            tools=[get_price],
            default_options={"store": False},
        )

        writer_agent = Agent(
            client=chat_client,
            name="WriterAgent",
            instructions=(
                "PriceAgentの取得結果に基づき、顧客向けの商品価格案内を"
                "日本語で簡潔な1文にまとめてください。価格は推測しないでください。"
            ),
            default_options={"store": False},
        )

        # PriceAgent は中間出力、WriterAgent は最終出力として公開する。
        workflow = SequentialBuilder(
            participants=[price_agent, writer_agent],
            intermediate_output_from=[price_agent],
            output_from=[writer_agent],
        ).build()

        question = "商品A001の単価を確認し、顧客向けの価格案内を作成してください。"
        print(f"=== User Input ===\n{question}")
        print("\n=== Workflow Streaming Events ===")

        # AgentResponseUpdate ではなく、WorkflowEvent を逐次取得する。
        stream = workflow.run(question, stream=True)
        counts = Counter()

        async for event in stream:
            counts[event.type] += 1
            print(f"\n[EVENT #{sum(counts.values())}] {event.type}")
            if event.executor_id is not None:
                print(f"  Executor: {event.executor_id}")
            if event.iteration is not None:
                print(f"  Superstep: {event.iteration}")
            if event.state is not None:
                print(f"  State: {event.state}")
            print(f"  Data Type: {type(event.data).__name__}")

            # WorkflowEvent の data に Agent のストリーミング Update が格納される。
            if isinstance(event.data, AgentResponseUpdate):
                update = event.data
                print(f"  Author: {update.author_name!r}")
                print(f"  Finish Reason: {update.finish_reason!r}")
                print(f"  Contents: {[(c.type, c.merge_mode) for c in update.contents]}")
                if update.text:
                    print(f"  Text: {update.text!r}")

        # Workflow の実行結果を取得する。Workflow を再実行するわけではない。
        result = await stream.get_final_response()
        outputs = result.get_outputs()

        print("\n=== Workflow Run Result ===")
        print(f"Type: {type(result).__name__}")
        print(f"Final State: {result.get_final_state()}")
        print(f"Intermediate Outputs: {len(result.get_intermediate_outputs())}")
        print(f"Outputs: {len(outputs)}")
        print(f"Output Types: {sorted({type(o).__name__ for o in outputs})}")

        # Workflow の output はストリーミング AgentResponseUpdate の場合がある。
        # 今回は最終 Executor が1つなので、その Update だけを集約する。
        print("\n=== Final Writer Response ===")
        if outputs and all(isinstance(o, AgentResponseUpdate) for o in outputs):
            response = AgentResponse.from_updates(outputs)
            print(response.text)
        else:
            for output in outputs:
                print(output)

        print("\n=== Event Summary ===")
        for event_type, count in counts.items():
            print(f"{event_type}: {count}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
