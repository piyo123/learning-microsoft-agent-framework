
import asyncio
import os

from openai import AsyncOpenAI
from agent_framework import Message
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

    messages = [
        Message(
            "system",
            ["Always respond in Japanese."]
        ),
        Message(
            "user",
            ["Microsoft Agent Frameworkとは何ですか？"]
        ),
    ]

    response = await chat_client.get_response(messages)

    print("=== Direct Chat Client Response ===")
    print(response.messages[0].text)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
