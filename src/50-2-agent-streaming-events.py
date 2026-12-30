import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatClient


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    price = {"A001": 150000, "A002": 35000}[product_id]
    print(f"[ACTUAL TOOL EXECUTION] get_price({product_id}) = {price}")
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

        agent = Agent(
            client=chat_client,
            name="PriceAgent",
            instructions=(
                "商品価格を案内するAgentです。"
                "get_priceを1回使用して、取得した単価を日本語で回答してください。"
            ),
            tools=[get_price],
            default_options={"store": False},
        )

        question = "商品A001の単価をget_priceで確認してください。"
        print(f"=== User Input ===\n{question}")
        print("\n=== Agent Streaming Updates ===")

        # stream=True を指定すると、完成した AgentResponse ではなく、AgentResponseUpdate が逐次返される。
        stream = agent.run(question, stream=True)

        update_count = 0

        # Update にはテキスト、Tool呼び出し要求、Tool実行結果が含まれる場合がある。
        # メタデータのみが含まれる場合もある。
        async for update in stream:
            update_count += 1
            print(f"\n[UPDATE #{update_count}] {type(update).__name__}")
            print(f"  role={update.role!r}, author={update.author_name!r}")
            print(f"  response_id={update.response_id!r}")
            print(f"  message_id={update.message_id!r}")
            print(f"  finish_reason={update.finish_reason!r}")
            print(f"  merge_mode={update.merge_mode!r}")

            if not update.contents:
                print("  (no contents)")

            for content in update.contents:
                print(f"  [{content.type}] merge_mode={content.merge_mode!r}")
                if content.type == "text":
                    print(f"    text={content.text!r}")
                elif content.type == "function_call":
                    print(f"    name={content.name!r}, call_id={content.call_id!r}")
                    print(f"    arguments={content.arguments!r}")
                elif content.type == "function_result":
                    print(f"    call_id={content.call_id!r}, result={content.result!r}")
                elif content.type == "usage":
                    print(f"    usage_details={content.usage_details}")

        # Framework が置換処理も考慮しながら、各 Update を集約する。
        # 同じAgent 実行の最終結果を取得するものであり、Agent を再実行するわけではない。
        response = await stream.get_final_response()

        print("\n=== Final Agent Response ===")
        print(f"Type: {type(response).__name__}")
        print(response.text)

        print("\n=== Final Message Structure ===")
        for message in response.messages:
            print(f"role={message.role}, contents={[c.type for c in message.contents]}")

        print("\n=== Execution Summary ===")
        print(f"Agent Runs: 1")
        print(f"Streaming Updates: {update_count}")
        print(f"Final Messages: {len(response.messages)}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
