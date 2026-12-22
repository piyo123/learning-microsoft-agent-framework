
import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentSession,
    ContextProvider,
    SessionContext,
)
from agent_framework.openai import OpenAIChatClient


# A fixed user ID for this learning exercise.
USER_ID = "learning-user"

# External memory storage independent of AgentSession.
MEMORY_DIR = Path(__file__).parent / "memory-store"


class JsonMemoryStore:
    """A simple file-based memory store."""

    def __init__(self, directory: Path):
        self.directory = directory

    def get_path(self, user_id: str) -> Path:
        return self.directory / f"{user_id}.json"

    def load(self, user_id: str) -> dict[str, str]:
        path = self.get_path(user_id)

        if not path.exists():
            return {}

        return json.loads(path.read_text(encoding="utf-8"))

    def save(
        self,
        user_id: str,
        memory: dict[str, str],
    ) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)

        path = self.get_path(user_id)

        path.write_text(
            json.dumps(memory, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


class SharedMemoryProvider(ContextProvider):
    """Load and save memory independently of sessions."""

    def __init__(
        self,
        store: JsonMemoryStore,
        user_id: str,
    ):
        super().__init__("shared_memory")
        self.store = store
        self.user_id = user_id

    async def before_run(
        self,
        *,
        agent: Any,
        session: AgentSession | None,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        print("[MEMORY] before_run")

        # Load memory from the external store.
        memory = self.store.load(self.user_id)
        print(f"[MEMORY] Loaded: {memory}")

        favorite = memory.get("favorite_editor")

        if favorite:
            context.extend_instructions(
                self.source_id,
                f"The user's favorite code editor is {favorite}.",
            )

    async def after_run(
        self,
        *,
        agent: Any,
        session: AgentSession | None,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        print("[MEMORY] after_run")

        # A simple extraction rule for this exercise.
        pattern = r"^私の好きなエディタは(VS Code|Cursor|Vim|Neovim)です。$"

        for message in context.input_messages:
            if message.role != "user":
                continue

            text = (message.text or "").strip()
            match = re.fullmatch(pattern, text)

            if not match:
                continue

            favorite = match.group(1)

            # Update the external memory store.
            memory = self.store.load(self.user_id)
            memory["favorite_editor"] = favorite
            self.store.save(self.user_id, memory)

            print(f"[MEMORY] Saved: {favorite}")


def create_agent() -> Agent:

    # OpenAI SDK で Azure OpenAI へ接続
    openai_client = AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"]  # ex. https://<resource_name>.openai.azure.com/openai/v1/
    )

    # OpenAI SDK のクライアントを Agent Framework へ渡す
    chat_client = OpenAIChatClient(
        model="gpt-6.1-sol",
        async_client=openai_client,
    )

    store = JsonMemoryStore(MEMORY_DIR)

    return Agent(
        client=chat_client,
        name="SharedMemoryAgent",
        instructions=(
            "You are a helpful assistant. "
            "Always respond in Japanese. "
            "If a user's preference is unknown, say so. "
            "Do not invent information about the user."
        ),
        context_providers=[
            SharedMemoryProvider(store, USER_ID),
        ],
    )


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "mode",
        choices=["save", "read"],
    )
    args = parser.parse_args()

    # A new Agent and Session are created for each process.
    agent = create_agent()
    session = agent.create_session()

    print(f"Session ID: {session.session_id}")

    if args.mode == "save":
        user_input = "私の好きなエディタはVS Codeです。"
    else:
        user_input = "私の好きなエディタは何ですか？"

    print(f"User: {user_input}")

    result = await agent.run(
        user_input,
        session=session,
    )

    print(f"Agent: {result.text}")

    print("=== Session State ===")
    print(session.state)

    print("=== External Memory ===")
    store = JsonMemoryStore(MEMORY_DIR)
    print(store.load(USER_ID))


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
