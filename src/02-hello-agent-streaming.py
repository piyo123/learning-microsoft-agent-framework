import asyncio
import os

from openai import AsyncOpenAI
from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient
from dotenv import load_dotenv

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

    agent = Agent(
        client=chat_client,
        name="LearningAgent",
        instructions="Always respond in Japanese.",
    )

    
    print("=== Streaming Response ===")

    async for update in agent.run(
        "Microsoft Agent Frameworkとは何ですか？",
        stream=True,
    ):
        if update.text:
            print(update.text, end="", flush=True)

    print()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())