import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, MCPStreamableHTTPTool
from agent_framework.openai import OpenAIChatClient


MCP_SERVER_URL = "https://learn.microsoft.com/api/mcp"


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
        name="McpLearningAgent",
        instructions=(
            "You are a technical assistant. "
            "Always respond in Japanese. "
            "Use Microsoft Learn MCP tools to search "
            "official documentation when answering questions. "
            "Do not invent documentation references. "
            "Include the source URLs in your answer."
        ),
    )


async def main():
    agent = create_agent()

    # Connect to the remote MCP server.
    async with MCPStreamableHTTPTool(
        name="Microsoft Learn",
        url=MCP_SERVER_URL,
    ) as mcp_tool:

        print(f"MCP Server: {MCP_SERVER_URL}")
        print("MCP connection established.")

        question = (
            "Microsoft Agent Frameworkの"
            "ContextProviderについて、"
            "Microsoft Learnの公式ドキュメントを検索し、"
            "役割を簡潔に説明してください。"
        )

        print(f"\nUser: {question}")

        result = await agent.run(
            question,
            tools=mcp_tool,
        )

        print("\n=== Agent Response ===")
        print(result.text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
