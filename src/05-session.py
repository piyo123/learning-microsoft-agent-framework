import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI
from agent_framework import Agent, InMemoryHistoryProvider
from agent_framework.openai import OpenAIChatClient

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

    #
    agent = Agent(
        client=chat_client,
        name="SessionAgent",
        instructions=(
            "You are a helpful assistant. "
            "Always respond in Japanese. "
            "Do not invent information about the user."
        ),
        context_providers=[
            InMemoryHistoryProvider()
        ],
    )

    # Create a session
    session = agent.create_session()

    print(f"Session ID: {session.session_id}")


    # First turn
    result = await agent.run(
        "私の好きなプログラミング言語はPythonです。",
        session=session,
    )
    print(f"Agent (1): {result.text}")


    # Second turn: reuse the same session
    result = await agent.run(
        "私の好きなプログラミング言語は何でしたか？",
        session=session,
    )
    print(f"Agent (2): {result.text}")


    # Create another independent session
    another_session = agent.create_session()

    print(f"New Session ID: {another_session.session_id}")

    result = await agent.run(
        "私の好きなプログラミング言語は何でしたか？",
        session=another_session,
    )

    print(f"Agent (new session): {result.text}")


    # show session state
    print("=== Session State ===")
    print(session.state)
    print()
    
    print("=== Messages in Session State ===")
    messages = session.state["in_memory"]["messages"]

    for i, message in enumerate(messages, start=1):
        print(f"{i}. role={message.role}, text={message.text}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
