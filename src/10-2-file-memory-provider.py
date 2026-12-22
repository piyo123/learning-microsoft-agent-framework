import argparse
import asyncio
import os, json
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from collections import Counter
from collections.abc import Awaitable, Callable

from agent_framework import (
    Agent,
    FileMemoryProvider,
    FileSystemAgentFileStore,
    FunctionMiddleware,
    FunctionInvocationContext,
)
from agent_framework.openai import OpenAIChatClient


# Memory is shared across sessions with the same scope.
MEMORY_SCOPE = "user-learning"

# Local directory for persistent memory.
MEMORY_ROOT = Path(__file__).parent / "agent-file-memory"


# Define class to observe function tool invocations without modifying them.
class ToolLoggingMiddleware(FunctionMiddleware):
    """Log each tool invocation as a single block."""

    def __init__(self):
        super().__init__()
        self.calls = []

    @staticmethod
    def format_value(value):
        """Format JSON and Unicode text for display."""

        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return value

        return json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        # Assign the call number before execution.
        call_number = len(self.calls) + 1

        record = {
            "number": call_number,
            "name": context.function.name,
            "arguments": context.arguments,
            "result": None,
            "error": None,
            "log": None,
        }

        self.calls.append(record)

        try:
            # Execute the actual tool.
            await call_next()

            record["result"] = context.result

        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise

        finally:
            # Build the entire log before printing.
            lines = [
                f"\n=== TOOL #{call_number} ===",
                f"Name: {record['name']}",
                "Arguments:",
                self.format_value(record["arguments"]),
                "Result:",
            ]

            result = record["result"]

            if isinstance(result, list):
                for item in result:
                    content = getattr(item, "text", None)

                    if content is not None:
                        lines.append(self.format_value(content))
                    else:
                        lines.append(self.format_value(item))

            else:
                lines.append(self.format_value(result))

            if record["error"]:
                lines.append(f"Error: {record['error']}")

            lines.append(f"=== END TOOL #{call_number} ===")

            # One print call keeps the log block together.
            record["log"] = "\n".join(lines)

    def print_summary(self) -> None:
        print("\n=== Tool Execution Logs ===")

        for record in self.calls:
            if record["log"] is not None:
                print(record["log"])

        print("\n=== Tool Call Summary ===")
        print(f"Total calls: {len(self.calls)}")

        counts = Counter(
            call["name"] for call in self.calls
        )

        for name, count in counts.items():
            print(f"  {name}: {count}")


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

    # Create a instance of the middleware
    tool_logger = ToolLoggingMiddleware()

    agent = Agent(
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
        middleware=[tool_logger],
    )

    return agent, tool_logger


async def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode",
        choices=["save", "read"],
    )

    args = parser.parse_args()

    agent, tool_logger = create_agent()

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


    tool_logger.print_summary()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
