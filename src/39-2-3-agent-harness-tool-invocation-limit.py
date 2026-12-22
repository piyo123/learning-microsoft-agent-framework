import asyncio
import json
import os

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

@tool(max_invocations=1)
def get_stock(product_id: str) -> int:
    """Get the available stock quantity for a product."""

    global tool_invocation_count

    tool_invocation_count += 1

    stock = PRODUCTS[product_id]["stock"]

    print(
        f"[TOOL #{tool_invocation_count}] "
        f"get_stock({product_id}) = {stock}"
    )

    return stock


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
        f"\n[MODEL REQUEST #{model_request_count}]"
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

        if item_type == "function_call_output":

            print(
                f" | Output: {item.get('output')}",
                end="",
            )

        print()


async def log_response(
    response: httpx.Response,
) -> None:

    request_id = response.request.extensions.get(
        "model_request_id"
    )

    if request_id is not None:

        print(
            f"[MODEL RESPONSE #{request_id}] "
            f"Status: {response.status_code}"
        )


# --------------------------------------------------
# Main
# --------------------------------------------------

async def main():

    global agent_run_count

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

            # Include detailed exception messages in tool results
            # sent to the model, enabling it to understand failures.
            # Warning: exception messages may contain sensitive data.
            function_invocation_configuration={
                "include_detailed_errors": True,
            },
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
ノートPC（A001）とモニター（A002）について、
以下の4つの情報をToolから取得してください。

1. A001の在庫数
2. A002の在庫数
3. A001の単価
4. A002の単価

これらの情報取得には依存関係がないため、
可能であれば複数のToolをまとめて呼び出してください。

Toolが使用できなかった場合は、
その事実を明示してください。

取得できなかった情報は推測せず、
未取得として報告してください。
"""

        print("=== Start Agent ===")

        agent_run_count += 1

        print(f"[AGENT RUN #{agent_run_count}]")

        response = await agent.run(task)

        print("\n=== Final Response ===")
        print(response.text)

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

    print("\n=== Tool Invocation Summary ===")

    for function_tool in [
        get_stock,
        get_price,
        calculate_total,
    ]:

        print(
            f"{function_tool.name}: "
            f"invocation_count="
            f"{function_tool.invocation_count}, "
            f"max_invocations="
            f"{function_tool.max_invocations}"
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())