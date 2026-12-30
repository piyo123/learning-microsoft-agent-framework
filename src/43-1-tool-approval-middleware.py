import asyncio
import json
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentSession,
    Content,
    Message,
    ToolApprovalMiddleware,
    create_always_approve_tool_response,
    create_always_approve_tool_with_arguments_response,
    tool,
)
from agent_framework.openai import OpenAIChatClient


PRODUCTS = {
    "A001": {"name": "ノートPC", "quantity": 12, "price": 150000},
    "A002": {"name": "モニター", "quantity": 20, "price": 35000},
    "A003": {"name": "キーボード", "quantity": 30, "price": 8000},
}


# 両方の Tool は、本来、呼び出しごとに承認が必要。
@tool(approval_mode="always_require")
def get_stock(product_id: str) -> dict:
    """Get the current stock quantity for a product ID."""
    print(f"[TOOL] get_stock({product_id})")
    product = PRODUCTS.get(product_id)

    if product is None:
        return {
            "success": False,
            "error_code": "PRODUCT_NOT_FOUND",
        }

    return {
        "success": True,
        "product_id": product_id,
        "quantity": product["quantity"],
    }


@tool(approval_mode="always_require")
def get_price(product_id: str) -> dict:
    """Get the current unit price in JPY for a product ID."""
    print(f"[TOOL] get_price({product_id})")
    product = PRODUCTS.get(product_id)

    if product is None:
        return {
            "success": False,
            "error_code": "PRODUCT_NOT_FOUND",
        }

    return {
        "success": True,
        "product_id": product_id,
        "price": product["price"],
    }


def auto_approve_stock(function_call: Content) -> bool:
    """アプリケーションが定義する自動承認ルール。"""

    # callback に渡されるのは承認要求ではなく function_call。
    # この実験は登録済みの固定ローカル Tool のみを使用する。
    # 名前だけで任意の Tool を信頼しない。
    if (
        function_call.type != "function_call"
        or function_call.hosted
        or function_call.name != "get_stock"
    ):
        return False

    arguments = function_call.parse_arguments()

    if not isinstance(arguments, dict):
        return False

    if set(arguments) != {"product_id"}:
        return False

    product_id = arguments["product_id"]

    if not isinstance(product_id, str) or product_id not in PRODUCTS:
        return False

    print(f"[AUTO APPROVAL RULE] get_stock({product_id})")

    return True


def handle_approval(request: Content) -> Content:
    """人間が承認範囲を選択する。"""

    if request.type != "function_approval_request":
        raise RuntimeError(f"Unexpected request: {request.type}")

    function_call = request.function_call

    if function_call is None:
        raise RuntimeError("Function call is missing.")

    print("\n=== Approval Required ===")
    print(f"Request ID: {request.id}")
    print(f"Tool: {function_call.name}")
    print("Arguments:")

    print(json.dumps(
        function_call.parse_arguments(),
        ensure_ascii=False,
        indent=2,
    ))

    # この学習用プログラムでは固定された読み取り専用 Tool だけを承認する。
    # 実アプリケーションでは、ここでも認証・認可・対象 Tool の検証が必要。
    if (
        function_call.type != "function_call"
        or function_call.hosted
        or function_call.name not in {"get_stock", "get_price"}
    ):
        print("[APPROVAL] Unexpected tool denied")

        return request.to_function_approval_response(
            approved=False
        )

    while True:
        print("y: 今回のみ承認")
        print("a: 同一Tool・同一引数をこのSessionで継続承認")
        print("t: 同一Toolを引数にかかわらずこのSessionで継続承認")
        print("n: 拒否")

        choice = input("Approval (y/a/t/n): ").strip().lower()

        if choice == "y":
            print("[APPROVAL] Once")

            return request.to_function_approval_response(
                approved=True
            )

        if choice == "a":
            print(
                "[APPROVAL] Always for this tool and exact arguments"
            )

            return create_always_approve_tool_with_arguments_response(
                request
            )

        if choice == "t":
            print("[APPROVAL] Always for this tool")

            return create_always_approve_tool_response(
                request
            )

        if choice == "n":
            print("[APPROVAL] Rejected")

            return request.to_function_approval_response(
                approved=False
            )

        print("y / a / t / n のいずれかを入力してください。")


def show_approval_state(
    session: AgentSession,
    middleware: ToolApprovalMiddleware,
) -> None:

    # 承認ルールは Middleware インスタンスではなく Session State に保存される。
    state = session.state.get(
        middleware.source_id, {}
    )

    rules = state.get("rules", [])

    print("\n=== Standing Approval Rules ===")
    print(f"Source ID: {middleware.source_id}")
    print(json.dumps(rules, ensure_ascii=False, indent=2))


async def run_case(
    agent: Agent,
    session: AgentSession,
    middleware: ToolApprovalMiddleware,
    title: str,
    question: str,
) -> None:

    print("\n" + "=" * 60)
    print(f"Case: {title}")
    print(f"Session ID: {session.session_id}")
    print(f"User: {question}")

    result = await agent.run(
        question,
        session=session,
    )

    manual_requests = 0
    resume_count = 0

    # 未解決の承認要求を受け取り、同一 Session で処理を再開する。
    # 自動承認された要求は、通常このループには現れない。
    while result.user_input_requests:

        # 実験用の安全策。
        # モデルが繰り返し要求しても無制限に再開しない。
        if resume_count >= 5:
            raise RuntimeError(
                "Maximum approval resume count reached."
            )

        responses = []

        for request in result.user_input_requests:
            manual_requests += 1
            responses.append(handle_approval(request))

        resume_count += 1

        result = await agent.run(
            Message(
                role="user",
                contents=responses,
            ),
            session=session,
        )

    print("\n=== Final Response ===")
    print(result.text)

    print(f"Manual Approval Requests: {manual_requests}")

    show_approval_state(session, middleware)


async def main() -> None:

    # OpenAI SDK で Azure OpenAI v1 API へ接続する。
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        # OpenAI SDK のクライアントを Agent Framework へ渡す。
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # ToolApprovalMiddleware を作成する。
        # get_stockの自動承認ルールを登録する。
        approval_middleware = ToolApprovalMiddleware(
            auto_approval_rules=[auto_approve_stock],
        )

        agent = Agent(
            client=chat_client,
            name="ProductAgent",
            instructions=(
                "あなたは商品情報を確認するAgentです。"
                "現在の質問で指定されたToolを必ず1回だけ呼び出してください。"
                "以前の会話で取得した情報は使い回さないでください。"
                "承認を拒否された場合は再試行せず、"
                "拒否されたことを伝えてください。"
                "取得できなかった情報は推測しないでください。"
                "日本語で簡潔に回答してください。"
            ),
            tools=[get_stock, get_price],
            middleware=[approval_middleware],
            default_options={"store": False},
        )

        session = agent.create_session()

        stock_question = (
            "商品A001の現在の在庫数を"
            "get_stockで確認してください。"
        )

        price_a = (
            "商品A001の現在の単価を"
            "get_priceで新たに取得してください。"
        )

        price_b = (
            "商品A002の現在の単価を"
            "get_priceで新たに取得してください。"
        )

        price_c = (
            "商品A003の現在の単価を"
            "get_priceで新たに取得してください。"
        )

        cases = [
            (
                "1: Application auto-approval",
                stock_question,
            ),
            (
                "2: Exact arguments standing approval (choose a)",
                price_a,
            ),
            (
                "3: Same tool and same arguments",
                price_a,
            ),
            (
                "4: Different arguments, one-time approval (choose y)",
                price_b,
            ),
            (
                "5: Same arguments, tool-wide approval (choose t)",
                price_b,
            ),
            (
                "6: Tool-wide standing approval, new arguments",
                price_c,
            ),
        ]

        for title, question in cases:
            await run_case(
                agent,
                session,
                approval_middleware,
                title,
                question,
            )

        # Agent と Middleware は同一のまま、Session だけを交換する。
        new_session = agent.create_session()

        await run_case(
            agent,
            new_session,
            approval_middleware,
            "7: New session (choose n)",
            price_a,
        )


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())