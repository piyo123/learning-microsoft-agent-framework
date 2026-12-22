import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, MCPStdioTool
from agent_framework.openai import OpenAIChatClient


SERVER_PATH = (
    Path(__file__).parent / "14-mcp-stdio-server.py"
).resolve()


def create_agent() -> Agent:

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

    return Agent(
        client=chat_client,
        name="InventoryAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use the get_stock tool to answer inventory questions. "
            "Do not invent stock quantities."
        ),
    )


async def main():
    agent = create_agent()

    print(f"Python: {sys.executable}")
    print(f"MCP Server Script: {SERVER_PATH}")

    async with MCPStdioTool(
        name="LocalInventory",
        command=sys.executable,
        args=[str(SERVER_PATH)],
    ) as mcp_tool:

        print("\n=== MCP Server Connected ===")

        # 1. Discover tools.
        print("\n=== Discovered Tools ===")

        for function in mcp_tool.functions:
            print(f"Name: {function.name}")
            print(f"Description: {function.description}")

            print("Input Schema:")
            print(
                json.dumps(
                    function.parameters(),
                    ensure_ascii=False,
                    indent=2,
                )
            )

        # 2. Run an agent using the MCP tool.
        question = "商品A001の在庫数を教えてください。"

        print("\n=== User Question ===")
        print(question)

        result = await agent.run(
            question,
            tools=mcp_tool,
        )

        print("\n=== Agent Response ===")
        print(result.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
