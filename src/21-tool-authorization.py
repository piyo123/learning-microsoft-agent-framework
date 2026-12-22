
import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    FunctionInvocationContext,
    Message,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# --------------------------------------------------
# 1. Mock database and authenticated user
# --------------------------------------------------

STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}


@dataclass(frozen=True)
class Principal:
    # 実際のアプリでは認証済みユーザーから取得する。
    user_id: str
    role: str


# 実験用のアクセス制御ルール
PERMISSIONS = {
    "viewer": {"stock:read"},
    "editor": {"stock:read", "stock:update"},
}


def has_permission(
    principal: Principal,
    permission: str,
) -> bool:
    return permission in PERMISSIONS.get(
        principal.role, set()
    )


# --------------------------------------------------
# 2. Function Tools
# --------------------------------------------------

@tool(approval_mode="never_require")
def get_stock(product_id: str) -> dict:
    """Get stock information for a product ID."""

    print(f"[TOOL] get_stock executed: {product_id}")

    product = STOCK.get(product_id)

    if product is None:
        return {"found": False, "product_id": product_id}

    return {
        "found": True,
        "product_id": product_id,
        **product,
    }


def create_update_stock_tool(principal: Principal): # Closure & Function Factory
    # 関数を生成する際、認証済みユーザーを固定する。
    # LLM から role や user_id を受け取らない。
    @tool(
        name="update_stock",
        approval_mode="always_require",
    )
    def update_stock(
        product_id: str,
        quantity: int,
    ) -> dict:
        """Update the stock quantity for a product ID."""

        # Tool 本体でも認可状況を確認する。
        # Middleware を経由しない直接実行に対する防御。
        if not has_permission(principal, "stock:update"):
            print("[TOOL] Authorization denied")
            return {
                "status": "forbidden",
                "message": "在庫変更権限がありません。",
            }

        if quantity < 0:
            return {
                "status": "invalid",
                "message": "在庫数は0以上にしてください。",
            }

        product = STOCK.get(product_id)

        if product is None:
            return {
                "status": "not_found",
                "product_id": product_id,
            }

        print(
            f"[TOOL] update_stock executed: "
            f"{product_id} -> {quantity}"
        )

        product["quantity"] = quantity

        return {
            "status": "updated",
            "product_id": product_id,
            "quantity": quantity,
        }

    return update_stock


# --------------------------------------------------
# 3. Authorization Middleware　(認可ミドルウェア)
# --------------------------------------------------

def create_authorization_middleware(
    principal: Principal,
):
    async def authorization_middleware(
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        function_name = context.function.name

        required_permissions = {
            "get_stock": "stock:read",
            "update_stock": "stock:update",
        }

        permission = required_permissions.get(function_name)

        # 未登録の Tool は拒否する
        if permission is None:
            print(f"[AUTHZ] Unknown tool: {function_name}")
            context.result = json.dumps({
                "status": "forbidden",
                "message": "未許可の Tool です。",
            }, ensure_ascii=False)
            return

        print(
            f"[AUTHZ] User={principal.user_id}, "
            f"Role={principal.role}, "
            f"Tool={function_name}"
        )

        if not has_permission(principal, permission):
            print(f"[AUTHZ] DENIED: {permission}")

            # call_next() を呼ばず、Tool 実行を阻止する。
            context.result = json.dumps({
                "status": "forbidden",
                "message": (
                    f"このユーザーには{permission}"
                    "の権限がありません。"
                ),
            }, ensure_ascii=False)
            return

        print(f"[AUTHZ] ALLOWED: {permission}")

        await call_next()

    return authorization_middleware


# --------------------------------------------------
# 4. Agent Factory
# --------------------------------------------------

def create_agent(principal: Principal) -> Agent:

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

    return Agent(
        client=chat_client,
        name="AuthorizationAgent",
        instructions=(
            "You are an inventory assistant. "
            "Always respond in Japanese. "
            "Use get_stock to read stock and update_stock to change stock quantities. "
            "Use the tool once for each requested operation. "
            "Follow authorization and approval results. "
            "If authorization is denied, do not retry the operation or claim it succeeded. "
            "Never invent results."
        ),
        tools=[
            get_stock,
            create_update_stock_tool(principal),
        ],
        middleware=[
            create_authorization_middleware(principal)
        ],
    )


# --------------------------------------------------
# 5. Run with Tool Approval
# --------------------------------------------------

async def run_test(
    principal: Principal,
    question: str,
) -> None:
    agent = create_agent(principal)
    session = agent.create_session()

    print("\n" + "=" * 60)
    print(f"User: {principal.user_id}")
    print(f"Role: {principal.role}")
    print(f"Question: {question}")

    result = await agent.run(
        question,
        session=session,
    )

    approval_round = 0

    # Agent からの複数回の承認依頼に備えたループ
    #  ex. 1: 在庫変更 Tool の承認、2: 1 の承認後に発生する可能性のあるその他の承認（今回はない）
    while result.user_input_requests:
        approval_round += 1

        # 実運用では承認回数・有効期限を制限する。
        if approval_round > 3:
            raise RuntimeError(
                "Too many approval rounds."
            )

        responses = []

        # 複数の Tool Call に備えたループ
        #  ex. 「商品A001の在庫を20台、B002の在庫を10台に変更してください」の場合、update_stock が2回呼ばれる
        for request in result.user_input_requests:
            if request.function_call is None:
                raise RuntimeError(
                    "Unexpected user input request."
                )

            print("\n=== Approval Required ===")
            print(f"Tool: {request.function_call.name}")
            print(f"Arguments: {request.function_call.arguments}")

            answer = await asyncio.to_thread(
                input,
                "Approve this tool call? (y/n): ",
            )

            approved = answer.strip().lower() == "y"

            print(
                "[APPROVAL] "
                + ("Approved" if approved else "Rejected")
            )

            responses.append(
                request.to_function_approval_response(
                    approved=approved
                )
            )

        result = await agent.run(
            Message(role="user", contents=responses),
            session=session,
        )

    print("\n=== Agent Response ===")
    print(result.text)
    print(f"Current Stock: {STOCK}")


# --------------------------------------------------
# 6. Main
# --------------------------------------------------

async def main():

    viewer = Principal(
        user_id="user001",
        role="viewer",
    )

    editor = Principal(
        user_id="user002",
        role="editor",
    )

    print("=== Initial Stock ===")
    print(STOCK)

    # Case 1: viewer が参照する。
    await run_test(
        viewer,
        "商品A001の在庫数を教えてください。",
    )

    # Case 2: viewer が変更を要求する。
    # 人間が承認しても認可で拒否される。
    await run_test(
        viewer,
        "商品A001の在庫数を20に変更してください。",
    )

    # Case 3: editor が変更を要求する。
    # 人間が承認すれば変更される。
    await run_test(
        editor,
        "商品A001の在庫数を20に変更してください。",
    )

    print("\n=== Final Stock ===")
    print(STOCK)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
