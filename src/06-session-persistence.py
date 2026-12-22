
import argparse
import asyncio
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, AgentSession, InMemoryHistoryProvider
from agent_framework.openai import OpenAIChatClient


SESSION_FILE = Path(__file__).with_name("session.json")


def create_agent() -> Agent:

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

    return Agent(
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


def print_history(session: AgentSession) -> None:
    print("=== Session History ===")

    messages = session.state["in_memory"]["messages"]

    for i, message in enumerate(messages, start=1):
        print(f"{i}. role={message.role}, text={message.text}")


async def save_session(agent: Agent) -> None:
    # Create a new session
    session = agent.create_session()

    print(f"Session ID: {session.session_id}")

    result = await agent.run(
        "私の好きなプログラミング言語はPythonです。",
        session=session,
    )

    print(f"Agent: {result.text}")

    # Serialize the entire session
    serialized = session.to_dict()

    # Persist the session to a JSON file
    SESSION_FILE.write_text(
        json.dumps(
            serialized,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(f"Session saved to: {SESSION_FILE}")

    print_history(session)


async def load_session(agent: Agent) -> None:
    # Read the serialized session from a file
    serialized = json.loads(
        SESSION_FILE.read_text(encoding="utf-8")
    )

    # Restore the session
    session = AgentSession.from_dict(serialized)

    print(f"Restored Session ID: {session.session_id}")

    print_history(session)

    # Continue the previous conversation
    result = await agent.run(
        "私の好きなプログラミング言語は何でしたか？",
        session=session,
    )

    print(f"Agent: {result.text}")

    # Save the updated conversation history
    SESSION_FILE.write_text(
        json.dumps(
            session.to_dict(),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print("Updated session saved.")


async def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["save", "load"],
    )

    args = parser.parse_args()

    if args.mode == "load" and not SESSION_FILE.exists():
        raise FileNotFoundError(
            f"Session file not found: {SESSION_FILE}"
        )

    agent = create_agent()

    if args.mode == "save":
        await save_session(agent)

    elif args.mode == "load":
        await load_session(agent)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
