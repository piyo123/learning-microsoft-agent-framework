import argparse
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FileMemoryProvider,
    FileSystemAgentFileStore,
)
from agent_framework.openai import OpenAIChatClient


# Memory is shared across sessions with the same scope.
MEMORY_SCOPE = "user-learning"

# Local directory for persistent memory.
MEMORY_ROOT = Path(__file__).parent / "agent-file-memory"


def create_agent() -> Agent:
    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"] # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    # Create a persistent file store.
    store = FileSystemAgentFileStore(MEMORY_ROOT)

    # Provide memory tools with a shared scope.
    memory_provider = FileMemoryProvider(
        store,
        scope=MEMORY_SCOPE,
    )

    return Agent(
        client=chat_client,
        name="FileMemoryAgent",
        instructions=(
            "You are a helpful assistant. "
            "Always respond in Japanese. "
            "Use the available file_memory_* tools to manage the user's preferences. "
            "When the user explicitly asks you to remember a preference, save it using a memory tool. "
            "When asked about a previous preference, search or read the memory files first. "
            "Do not invent user preferences."
        ),
        context_providers=[memory_provider],
    )


async def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["save", "read"],
    )

    args = parser.parse_args()

    agent = create_agent()

    # Each execution creates a new session.
    session = agent.create_session()

    print(f"Session ID: {session.session_id}")
    print(f"Memory Scope: {MEMORY_SCOPE}")

    if args.mode == "save":
        user_input = (
            "私の好きなコードエディタはVS Codeです。"
            "この情報を、次の会話でも使えるように"
            "Memoryファイルへ保存してください。"
        )

    else:
        user_input = (
            "以前伝えた私の好きなコードエディタは"
            "何でしたか？Memoryを確認して回答してください。"
        )

    print(f"User: {user_input}")

    result = await agent.run(
        user_input,
        session=session,
    )

    print("=== Agent Response ===")
    print(result.text)

    # Inspect created memory files.
    print("=== Memory Files ===")

    if MEMORY_ROOT.exists():
        files = sorted(
            p for p in MEMORY_ROOT.rglob("*")
            if p.is_file()
        )

        if files:
            for path in files:
                print(path.relative_to(MEMORY_ROOT))
        else:
            print("No files found.")
    else:
        print("Memory directory does not exist.")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
