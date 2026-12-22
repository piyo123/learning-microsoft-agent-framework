import asyncio
import json
import os
import time

import httpx

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import Agent, tool
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# Execution counters
# --------------------------------------------------

agent_run_count = 0
model_request_count = 0
tool_invocation_count = 0
run_start_time = 0.0
tool_started_event: asyncio.Event

resource_acquired = False
resource_released = False


def elapsed() -> float:
    return time.monotonic() - run_start_time


# --------------------------------------------------
# Product data
# --------------------------------------------------

PRODUCTS = {
    "A001": {
        "name": "ノートPC",
        "stock": 12,
        "price": 150000,
    },
    "A002": {
        "name": "モニター",
        "stock": 20,
        "price": 35000,
    },
}


# --------------------------------------------------
# Tools
# --------------------------------------------------

@tool
async def get_stock(product_id: str) -> int:
    """Get the available stock quantity for a product."""

    global tool_invocation_count
    global resource_acquired
    global resource_released

    tool_invocation_count += 1

    print(
        f"[{elapsed():.2f}s] "
        f"[TOOL START] get_stock({product_id})"
    )

    # Simulate resource acquisition.
    resource_acquired = True
    resource_released = False

    print(
        f"[{elapsed():.2f}s] "
        "[RESOURCE ACQUIRED]"
    )

    # Notify the application that the tool has started.
    tool_started_event.set()

    try:

        # Simulate a slow external service.
        await asyncio.sleep(15)

        stock = PRODUCTS[product_id]["stock"]

        print(
            f"[{elapsed():.2f}s] "
            f"[TOOL END] get_stock({product_id}) = {stock}"
        )

        return stock

    except asyncio.CancelledError:

        print(
            f"[{elapsed():.2f}s] "
            f"[TOOL CANCELLED] get_stock({product_id})"
        )

        # Propagate cancellation to the caller.
        raise

    finally:

        # Release resources on normal completion, failure or cancellation.
        # Simulate resource cleanup.
        resource_released = True

        print(
            f"[{elapsed():.2f}s] "
            "[RESOURCE RELEASED]"
        )


@tool
def get_price(product_id: str) -> int:
    """Get the unit price of a product in Japanese yen."""

    global tool_invocation_count

    tool_invocation_count += 1

    price = PRODUCTS[product_id]["price"]

    print(
        f"[TOOL #{tool_invocation_count}] "
        f"get_price({product_id}) = {price:,}"
    )

    return price


@tool
def calculate_total(
    unit_price: int,
    quantity: int,
) -> int:
    """Calculate the total price for a product quantity."""

    global tool_invocation_count

    tool_invocation_count += 1

    total = unit_price * quantity

    print(
        f"[TOOL #{tool_invocation_count}] "
        f"calculate_total({unit_price:,}, {quantity}) "
        f"= {total:,}"
    )

    return total


# --------------------------------------------------
# HTTP Event Hooks
# --------------------------------------------------

async def log_request(
    request: httpx.Request,
) -> None:

    global model_request_count

    if not (
        request.method == "POST"
        and request.url.path.endswith("/responses")
    ):
        return

    model_request_count += 1

    request.extensions["model_request_id"] = (
        model_request_count
    )

    body = json.loads(
        await request.aread()
    )

    input_items = body.get("input", [])

    print(
        f"\n[{elapsed():.2f}s] "
        f"[MODEL REQUEST #{model_request_count}]"
    )

    print(
        f"Model: {body.get('model')}"
    )

    print(
        f"Store: {body.get('store')}"
    )

    print(
        "Previous Response ID: "
        f"{body.get('previous_response_id')}"
    )

    print(
        f"Tool Choice: {body.get('tool_choice')}"
    )

    print(
        f"Available Tools: {len(body.get('tools') or [])}"
    )

    print("Input item types:")

    for item in input_items:

        item_type = item.get("type", "unknown")

        print(f"  - {item_type}", end="")

        if item_type == "function_call":

            print(
                f" | Tool: {item.get('name')}",
                end="",
            )

        if item_type in (
            "function_call",
            "function_call_output",
        ):

            print(
                f" | Call ID: {item.get('call_id')}",
                end="",
            )

        print()


async def log_response(
    response: httpx.Response,
) -> None:

    request_id = response.request.extensions.get("model_request_id")

    if request_id is not None:

        print(
            f"[{elapsed():.2f}s] "
            f"[MODEL RESPONSE #{request_id}] "
            f"Status: {response.status_code}"
        )


# --------------------------------------------------
# Main
# --------------------------------------------------

async def main():

    global agent_run_count
    global run_start_time
    global tool_started_event

    tool_started_event = asyncio.Event()

    http_client = httpx.AsyncClient(
        event_hooks={
            "request": [log_request],
            "response": [log_response],
        }
    )

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        http_client=http_client,
    ) as openai_client:

        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        agent = Agent(
            client=chat_client,
            name="PurchaseAgent",
            instructions=(
                "You are a purchasing specialist. "
                "Always retrieve stock and price using the provided tools. "
                "Use calculate_total for multiplication. "
                "Do not invent product information. "
                "Respond in Japanese."
            ),
            tools=[
                get_stock,
                get_price,
                calculate_total,
            ],
            default_options={"store": False},
        )

        task = """
ノートPC（A001）を10台購入したいです。

以下の順序で確認してください。

1. get_stock Toolで在庫数を取得する。
2. 在庫数の取得が完了した後、
   get_price Toolで単価を取得する。
3. 単価の取得が完了した後、
   calculate_total Toolで合計金額を計算する。

各Toolは順番に1つずつ実行してください。
複数のToolをまとめて呼び出さないでください。

Toolが使用できなかった場合は、
その事実を明示してください。

未取得の情報は推測せず、
未実行のToolを実行済みとして報告しないでください。

在庫数、単価、購入可否、合計金額を
報告してください。
"""

        print("=== Start Agent ===")

        agent_run_count += 1

        print(f"[AGENT RUN #{agent_run_count}]")

        run_start_time = time.monotonic()

        # Wrap Agent.run() in a coroutine.
        async def run_agent():
            return await agent.run(task)

        # Schedule the agent run as an independent asyncio Task.
        agent_task = asyncio.create_task(
            run_agent(),
            name="PurchaseAgentTask",
        )

        try:

            # Wait until the tool starts.
            # This timeout prevents an indefinite wait
            # if the model does not invoke get_stock.
            await asyncio.wait_for(
                tool_started_event.wait(),
                timeout=60.0,
            )

            print(
                f"[{elapsed():.2f}s] "
                "[APPLICATION] Tool start detected"
            )

            # Simulate a user requesting cancellation.
            await asyncio.sleep(3)

            print(
                f"[{elapsed():.2f}s] "
                "[APPLICATION] Requesting cancellation"
            )

            cancellation_requested = agent_task.cancel()

            print(
                f"Cancellation Requested: "
                f"{cancellation_requested}"
            )

            # Wait for the task to finish cancellation
            # and perform resource cleanup.
            response = await agent_task

            print("\n=== Final Response ===")
            print(response.text)

        except asyncio.CancelledError:

            print(
                f"[{elapsed():.2f}s] "
                "[APPLICATION] Agent cancellation confirmed"
            )

        except TimeoutError:

            print(
                "[APPLICATION] Tool did not start "
                "within the waiting period."
            )

            # Request cooperative cancellation of the agent task.
            agent_task.cancel()

            try:
                # Await the task to ensure cancellation and cleanup complete.
                await agent_task
            except asyncio.CancelledError:
                pass

        finally:

            total_duration = elapsed()

            print("\n=== Task State ===")

            print(f"Task Done: {agent_task.done()}")
            print(f"Task Cancelled: {agent_task.cancelled()}")

            print("\n=== Resource State ===")

            print(f"Resource Acquired: {resource_acquired}")
            print(f"Resource Released: {resource_released}")

            print(
                f"\nTotal Agent Run Duration: "
                f"{total_duration:.2f} seconds"
            )

    print("\n=== Execution Summary ===")

    print(
        f"Agent Runs: {agent_run_count}"
    )

    print(
        f"Model Requests: {model_request_count}"
    )

    print(
        f"Tool Invocations: {tool_invocation_count}"
    )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())