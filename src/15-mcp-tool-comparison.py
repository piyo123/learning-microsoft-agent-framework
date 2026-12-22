import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    FunctionMiddleware,
    MCPStdioTool,
    tool,
)
from agent_framework.openai import OpenAIChatClient


SERVER_PATH = (
    Path(__file__).parent / "14-mcp-stdio-server.py"
).resolve()

STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}


# --------------------------------------------------
# 1. Function Tool
# --------------------------------------------------

@tool(
    name="get_stock",
    description="Get the current stock quantity for a product ID.",
)
def get_stock(product_id: str) -> dict:
    """Get stock for a product ID such as A001 or B002."""

    print(f"[LOCAL FUNCTION] get_stock({product_id})")

    product = STOCK.get(product_id)

    if product is None:
        return {
            "product_id": product_id,
            "found": False,
            "message": "商品が見つかりません。",
        }

    return {
        "product_id": product_id,
        "found": True,
        "name": product["name"],
        "quantity": product["quantity"],
    }


# --------------------------------------------------
# 2. Function Middleware
# --------------------------------------------------

class ToolLoggingMiddleware(FunctionMiddleware):
    """Observe tool calls in invocation-start order."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        record = {
            "number": len(self.calls) + 1,
            "name": context.function.name,
            "arguments": dict(context.arguments),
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
        print("\n=== Tool Execution Logs ===")

        for record in self.calls:
            print(f"\n=== TOOL #{record['number']} ===")
            print(f"Name: {record['name']}")

            print("Arguments:")
            print(format_value(record["arguments"]))

            print("Result:")
            result = record["result"]

            if isinstance(result, list):
                for item in result:
                    text = getattr(item, "text", None)
                    print(format_value(
                        text if text is not None else item
                    ))
            else:
                print(format_value(result))

            if record["error"]:
                print(f"Error: {record['error']}")

            print(f"=== END TOOL #{record['number']} ===")

        print(f"\nTotal tool calls: {len(self.calls)}")


def format_value(value):
    """Pretty-print JSON and Unicode text."""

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


# --------------------------------------------------
# 3. Agent Factory
# --------------------------------------------------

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
        name="InventoryAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use the get_stock tool when asked for inventory. "
            "Do not invent stock quantities."
        ),
        middleware=[tool_logger],
    )

    return agent, tool_logger


# --------------------------------------------------
# 4. Compare Function Tool and MCP Tool
# --------------------------------------------------

async def run_comparison(label, tools):

    agent, tool_logger = create_agent()

    question = "商品A001の在庫数を教えてください。"

    print("\n" + "=" * 60)
    print(f"=== {label} ===")
    print(f"User: {question}")

    result = await agent.run(
        question,
        tools=tools,
    )

    print("\n=== Agent Response ===")
    print(result.text)

    tool_logger.print_summary()


async def main():

    # Case 1: Local Function Tool
    print("=== Local Function Tool Schema ===")
    print(format_value(get_stock.parameters()))

    await run_comparison(
        label="Function Tool",
        tools=[get_stock],
    )

    # Case 2: MCP Tool
    async with MCPStdioTool(
        name="LocalInventory",
        command=sys.executable,
        args=[str(SERVER_PATH)],
    ) as mcp_tool:

        print("\n=== MCP Tool Schema ===")

        for function in mcp_tool.functions:
            print(f"Name: {function.name}")
            print(format_value(function.parameters()))

        await run_comparison(
            label="MCP Tool",
            tools=mcp_tool,
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
