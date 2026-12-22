
import asyncio
import os
from typing import Annotated
from dotenv import load_dotenv

from openai import AsyncOpenAI
from pydantic import Field

from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatClient


# Function Tool
@tool(
    name="get_stock",
    description="Get the available stock quantity for a product.",
    approval_mode="never_require",
)
def get_stock(
    product_id: Annotated[
        str,
        Field(description="Product ID, such as A001 or B002."),
    ],
) -> int:
    stocks = {
        "A001": 15,
        "B002": 8,
        "C003": 0,
    }

    print(f"[TOOL CALLED] get_stock(product_id={product_id!r})")

    return stocks.get(product_id, -1)


async def main():

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"]  # ex. https://<resource_name>.openai.azure.com/openai/v1
        )
    
    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )
    
    # Agent に Function Tool を登録
    agent = Agent(
        client=chat_client,
        name="StockAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock to check product stock. "
            "A result of -1 means the product ID was not found. "
            "Do not invent stock quantities."
        ),
        tools=[get_stock],
    )

    print("=== Agent Started ===")

    result = await agent.run(
        "商品ID A001の在庫を確認してください。",
        # options={"tool_choice": "required"}    # force the agent to call the function. option values: auto, required, none 
    )

    print("=== Agent Response ===")
    print(result.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
