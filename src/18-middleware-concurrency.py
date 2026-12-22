import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from datetime import datetime

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Function Tool
# --------------------------------------------------

@tool(
    name="get_stock",
    description="Get the current stock quantity for one product ID.",
)
async def get_stock(product_id: str) -> dict:
    """Get stock for a product ID such as A001 or B002."""

    print(f"[TOOL] Start: {product_id}")

    # Simulate an asynchronous API call.
    await asyncio.sleep(2)

    stock = {
        "A001": {"name": "ノートPC", "quantity": 12},
        "B002": {"name": "モニター", "quantity": 5},
    }

    product = stock.get(product_id)

    print(f"[TOOL] End: {product_id}")

    if product is None:
        return {"found": False, "product_id": product_id}

    return {
        "found": True,
        "product_id": product_id,
        **product,
    }


# --------------------------------------------------
# 2. Timing Middleware
# --------------------------------------------------

class TimingMiddleware:
    def __init__(self):
        self.calls = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        # Timestamp for display, monotonic clock for duration.
        start_time = datetime.now()
        start = time.perf_counter()

        record = {
            "name": context.function.name,
            "arguments": dict(context.arguments),
            "start_time": start_time,
            "start": start,
            "end_time": None,
            "end": None,
            "duration": None,
            "error": None,
        }

        self.calls.append(record)

        try:
            await call_next()

        except Exception as exc:
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise

        finally:
            record["end_time"] = datetime.now()
            record["end"] = time.perf_counter()
            record["duration"] = record["end"] - start

    def print_summary(self):
        print("\n=== Tool Timing Summary ===")

        for index, record in enumerate(self.calls, 1):
            print(f"\nTool #{index}: {record['name']}")
            print(f"Arguments: {record['arguments']}")
            print(
                "Start: "
                f"{record['start_time']:%H:%M:%S.%f}"
            )
            print(
                "End:   "
                f"{record['end_time']:%H:%M:%S.%f}"
            )
            print(
                f"Duration: {record['duration']:.3f} sec"
            )

            if record["error"]:
                print(f"Error: {record['error']}")

        # Determine whether invocation intervals overlap.
        overlaps = []

        for i, first in enumerate(self.calls):
            for second in self.calls[i + 1:]:
                if (
                    first["start"] < second["end"]
                    and second["start"] < first["end"]
                ):
                    overlaps.append((
                        first["arguments"],
                        second["arguments"],
                    ))

        print(f"\nTotal tool calls: {len(self.calls)}")
        print(f"Overlapping pairs: {len(overlaps)}")

        for first, second in overlaps:
            print(f"  {first} <-> {second}")

        if self.calls:
            elapsed = (
                max(r["end"] for r in self.calls)
                - min(r["start"] for r in self.calls)
            )
            print(f"Tool execution span: {elapsed:.3f} sec")


# --------------------------------------------------
# 3. Agent Factory
# --------------------------------------------------

def create_agent(
    allow_concurrent: bool,
) -> tuple[Agent, TimingMiddleware]:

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

    # Toolの並列実行を制御する。
    # True（既定値）: 同じLLM応答に含まれる複数のTool Callを並行実行する。
    # False: 複数のTool Callを逐次実行する。
    #
    # この設定はAgent Framework側でのTool実行方法を制御する。
    # LLMが1回の応答で複数のTool Callを生成できるかどうかとは別の設定。
    chat_client.function_invocation_configuration[
        "allow_concurrent_invocation"
    ] = allow_concurrent  # Default: True

    timing_logger = TimingMiddleware()

    agent = Agent(
        client=chat_client,
        name="ConcurrencyAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "When asked for multiple products, call get_stock "
            "separately for each product. "
            "The stock lookups are independent, so request "
            "both tool calls in the same response if possible. "
            "Do not invent stock quantities."
        ),
        tools=[get_stock],
        middleware=[timing_logger.process],
    )

    return agent, timing_logger


# --------------------------------------------------
# 4. Run Experiment
# --------------------------------------------------

async def run_experiment(allow_concurrent: bool):

    print("\n" + "=" * 60)
    print(f"allow_concurrent_invocation = {allow_concurrent}")

    agent, timing_logger = create_agent(allow_concurrent)

    question = (
        "商品A001とB002の在庫数をそれぞれ確認してください。"
        "両方ともget_stockで取得してください。"
    )

    print(f"User: {question}")

    total_start = time.perf_counter()

    result = await agent.run(question)

    total_elapsed = time.perf_counter() - total_start

    print("\n=== Agent Response ===")
    print(result.text)

    timing_logger.print_summary()

    print(f"\nAgent run elapsed: {total_elapsed:.3f} sec")


async def main():

    # First: Concurrent tool execution.
    await run_experiment(allow_concurrent=True)

    # Second: Sequential tool execution.
    await run_experiment(allow_concurrent=False)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
