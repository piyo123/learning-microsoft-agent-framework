import asyncio
import json
import os
from collections import Counter
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionMiddleware,
    FunctionInvocationContext,
    MCPStreamableHTTPTool,
)
from agent_framework.openai import OpenAIChatClient


MCP_SERVER_URL = "https://learn.microsoft.com/api/mcp"


def format_value(value, max_length=None):
    """Format values as readable JSON, including Japanese text."""

    if hasattr(value, "model_dump"):
        value = value.model_dump()

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return value[:max_length] if max_length else value

    output = json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        default=str,
    )

    if max_length and len(output) > max_length:
        return output[:max_length] + "\n... (truncated)"

    return output


class ToolLoggingMiddleware(FunctionMiddleware):
    """Record tool calls without changing their behavior."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        call_number = len(self.calls) + 1

        record = {
            "number": call_number,
            "name": context.function.name,
            "arguments": context.arguments,
            "result": None,
            "error": None,
        }

        self.calls.append(record)

        try:
            await call_next()
            record["result"] = context.result

        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise

    def print_summary(self):
        print("\n=== MCP Tool Execution Logs ===")

        # Display in invocation-start order.
        for record in self.calls:
            print(f"\n=== TOOL #{record['number']} ===")
            print(f"Name: {record['name']}")

            print("Arguments:")
            print(format_value(record["arguments"]))

            print("Result:")

            result = record["result"]

            if isinstance(result, list):
                for item in result:
                    content = getattr(item, "text", None)
                    print(
                        format_value(
                            content if content is not None else item,
                            max_length=800,
                        )
                    )
            else:
                print(format_value(result, max_length=800))

            if record["error"]:
                print(f"Error: {record['error']}")

            print(f"=== END TOOL #{record['number']} ===")

        print("\n=== Tool Call Summary ===")
        print(f"Total calls: {len(self.calls)}")

        counts = Counter(
            record["name"] for record in self.calls
        )

        for name, count in counts.items():
            print(f"  {name}: {count}")


def create_agent() -> tuple[Agent, ToolLoggingMiddleware]:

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

    tool_logger = ToolLoggingMiddleware()

    agent = Agent(
        client=chat_client,
        name="McpDiscoveryAgent",
        instructions=(
            "You are a technical assistant. "
            "Always respond in Japanese. "
            "Use Microsoft Learn MCP tools for documentation searches. "
            "Include source URLs in your response. "
            "Do not invent references."
        ),
        middleware=[tool_logger],
    )

    return agent, tool_logger


async def main():
    agent, tool_logger = create_agent()

    async with MCPStreamableHTTPTool(
        name="Microsoft Learn",
        url=MCP_SERVER_URL,
    ) as mcp_tool:

        print(f"MCP Server: {MCP_SERVER_URL}")

        # -------------------------------------------------
        # 1. MCP Tool Discovery
        # -------------------------------------------------
        functions = mcp_tool.functions

        print("\n=== Discovered MCP Tools ===")
        print(f"Total tools: {len(functions)}")

        for function in functions:
            print("\n" + "-" * 60)
            print(f"Name: {function.name}")
            print(f"Description: {function.description}")

            print("Input Schema:")
            print(format_value(function.parameters()))

        # -------------------------------------------------
        # 2. MCP Tool Calling by the LLM
        # -------------------------------------------------
        question = (
            "Microsoft Agent FrameworkのContextProviderについて、"
            "Microsoft Learn MCP Serverの検索Toolを使って"
            "公式ドキュメントを調べてください。"
            "参照URL付きで簡潔に説明してください。"
        )

        print("\n=== User Question ===")
        print(question)

        result = await agent.run(
            question,
            tools=mcp_tool,
        )

        print("\n=== Agent Response ===")
        print(result.text)

        # -------------------------------------------------
        # 3. Observe MCP Tool execution
        # -------------------------------------------------
        tool_logger.print_summary()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
