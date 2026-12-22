
import asyncio
import json
import os
from typing import Any, Literal

from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, Field

from agent_framework import (
    Agent,
    AgentSession,
    ContextProvider,
    SessionContext,
)
from agent_framework.openai import OpenAIChatClient


class KazMemoryDecision(BaseModel):
    """A proposed update to the user's memory."""

    operation: Literal["update", "none"] = Field(
        description="Whether memory should be updated."
    )
    value: str = Field(
        description="New favorite editor, or empty string."
    )
    evidence: str = Field(
        description="Exact supporting text from the user."
    )


class KazLLMMemoryProvider(ContextProvider):
    """Extract memory candidates using a separate LLM agent."""

    def __init__(self, extractor_agent: Agent):
        super().__init__("user_memory")
        self.extractor_agent = extractor_agent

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

        # Read only the new user input
        user_messages = [
            message.text
            for message in context.input_messages
            if message.role == "user" and message.text
        ]

        if not user_messages:
            return

        user_input = "\n".join(user_messages)

        # Send the current memory and user input to the extractor
        extraction_input = json.dumps(
            {
                "current_memory": state.get("favorite_editor"),
                "user_input": user_input,
            },
            ensure_ascii=False,
        )

        result = await self.extractor_agent.run(
            extraction_input,
            options={"response_format": KazMemoryDecision},
        )

        decision = result.value

        if not isinstance(decision, KazMemoryDecision):
            print("[MEMORY] Invalid extraction result")
            return

        print(
            "[MEMORY] LLM Decision:",
            decision.model_dump(),
        )

        # Validate the proposed memory update
        if decision.operation != "update":
            print("[MEMORY] No update")
            return

        value = decision.value.strip()
        evidence = decision.evidence.strip()

        if (
            not value
            or not evidence
            or evidence not in user_input
            or value.casefold() not in evidence.casefold()
        ):
            print("[MEMORY] Rejected: invalid evidence")
            return

        # Persist the validated memory in session state
        state["favorite_editor"] = value

        print(f"[MEMORY] Saved: {value}")


def create_chat_client() -> OpenAIChatClient:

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

    return chat_client


async def main():
    chat_client = create_chat_client()

    # Agent used only for memory extraction
    extractor_agent = Agent(
        client=chat_client,
        name="MemoryExtractor",
        instructions=(
            "Extract the user's current favorite code editor. "
            "The input is JSON containing current_memory and user_input. "
            "Only use explicit statements in user_input as evidence. "
            "Do not treat questions, comparisons, or hypothetical "
            "statements as confirmed preferences. "
            "If the user explicitly states a new preference or "
            "says they switched editors, choose operation='update'. "
            "Otherwise choose operation='none'. "
            "For updates, return the editor name as value and "
            "an exact supporting substring as evidence. "
            "For no update, return empty value and evidence. "
            "Never infer a preference from current_memory alone."
        ),
    )

    # Main conversational agent
    agent = Agent(
        client=chat_client,
        name="MemoryAgent",
        instructions=(
            "You are a helpful assistant. "
            "Always respond in Japanese. "
            "Do not invent information about the user."
        ),
        context_providers=[
            KazLLMMemoryProvider(extractor_agent)
        ],
    )

    session = agent.create_session()

    inputs = [
        "私の好きなエディタはVS Codeです。",
        "私の好きなエディタは何ですか？",
        "最近Cursorに乗り換えました。",
        "私の好きなエディタは何ですか？",
    ]

    for i, user_input in enumerate(inputs, start=1):
        print(f"\n=== Turn {i} ===")
        print(f"User: {user_input}")

        result = await agent.run(
            user_input,
            session=session,
        )

        print(f"Agent: {result.text}")
        print(
            "Stored Memory:",
            session.state.get("user_memory"),
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
