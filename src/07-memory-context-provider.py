
import asyncio
import os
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


class UserMemoryProvider(ContextProvider):
    """Store and inject the user's favorite editor."""

    def __init__(self):
        super().__init__("user_memory")

    async def before_run(
        self,
        *,
        agent: Any,
        session: AgentSession | None,
        context: SessionContext,
        state: dict[str, Any],
    ) -> None:
        print("[MEMORY] before_run")

        favorite = state.get("favorite_editor")

        if favorite:
            print(f"[MEMORY] Loaded: {favorite}")

            context.extend_instructions(
                self.source_id,
                f"The user's favorite editor is {favorite}.",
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

        prefix = "私の好きなエディタは"
        suffix = "です。"

        for message in context.input_messages:
            if message.role != "user":
                continue

            text = (message.text or "").strip()

            if text.startswith(prefix) and text.endswith(suffix):
                favorite = text[len(prefix):-len(suffix)].strip()

                if favorite:
                    state["favorite_editor"] = favorite
                    print(f"[MEMORY] Saved: {favorite}")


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
        name="MemoryAgent",
        instructions=(
            "You are a helpful assistant. "
            "Always respond in Japanese. "
            "If you do not know something, say so."
        ),
        context_providers=[
            UserMemoryProvider(),
        ],
    )

    session = agent.create_session()

    print("=== First Turn ===")

    result = await agent.run(
        "私の好きなエディタはVS Codeです。",
        session=session,
    )

    print(f"Agent: {result.text}")

    print("\n=== Stored Memory ===")
    print(session.state.get("user_memory"))

    print("\n=== Second Turn ===")

    result = await agent.run(
        "私の好きなエディタは何ですか？",
        session=session,
    )

    print(f"Agent: {result.text}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
