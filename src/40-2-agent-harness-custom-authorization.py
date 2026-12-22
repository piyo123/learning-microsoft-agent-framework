import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from dotenv import load_dotenv
from openai import AsyncOpenAI
from agent_framework import (
    Agent,
    FunctionInvocationContext,
    FunctionMiddleware,
    tool,
)
from agent_framework.openai import OpenAIChatClient


# ============================================================
# Product Data
# ============================================================

STOCK = {
    "A001": 12,
    "A002": 20,
}

PRICES = {
    "A001": 150_000,
    "A002": 35_000,
}


# ============================================================
# Principal
# ============================================================

@dataclass(frozen=True)
class Principal:
    # 学習用の模擬認証済みユーザー。
    # 本番では認証済み ID から取得する。
    user_id: str
    role: str


# ============================================================
# Authorization Policy
# ============================================================

# 許可する (Tool 名, 商品 ID) の組み合わせを定義する。
PERMISSIONS = {
    "viewer": frozenset({
        ("get_stock", "A001"),
        ("get_stock", "A002"),
    }),
    "buyer": frozenset({
        ("get_stock", "A001"),
        ("get_stock", "A002"),
        ("get_price", "A001"),
    }),
}


class AuthorizationPolicy:

    def is_allowed(
        self,
        principal: Principal,
        tool_name: str,
        product_id: str | None,
    ) -> bool:

        # 未知の Role、Tool、商品 ID は許可しない（Default Deny）。
        return (tool_name, product_id) in PERMISSIONS.get(
            principal.role, frozenset()
        )


# ============================================================
# Authorization Middleware
# ============================================================

class AuthorizationMiddleware(FunctionMiddleware):

    def __init__(
        self,
        principal: Principal,
        policy: AuthorizationPolicy,
    ):
        # LLM から user_id や role を受け取らず、
        # アプリケーション側で固定する。
        self.principal = principal
        self.policy = policy

        self.allowed_calls = 0
        self.denied_calls = 0

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:

        tool_name = context.function.name
        arguments = context.arguments

        # 認可対象となる引数を確認する。
        # 想定外の引数や型であれば許可しない。
        product_id = None

        if (
            isinstance(arguments, Mapping)
            and set(arguments) == {"product_id"}
        ):
            value = arguments["product_id"]

            if isinstance(value, str):
                product_id = value

        # 認可ポリシーに判断を委ねる。
        allowed = self.policy.is_allowed(
            self.principal,
            tool_name,
            product_id,
        )

        audit = (
            f"user={self.principal.user_id} "
            f"role={self.principal.role} "
            f"tool={tool_name} "
            f"product_id={product_id!r}"
        )

        # ----------------------------------------------------
        # Access Denied
        # ----------------------------------------------------

        if not allowed:
            self.denied_calls += 1

            print(f"[AUTHZ DENIED] {audit}")

            # Tool 本体は実行しない。
            # 拒否を Tool 結果としてモデルに返し、
            # Agent Loop は継続させる。
            context.result = json.dumps(
                {
                    "success": False,
                    "error_code": "ACCESS_DENIED",
                    "message": (
                        "Access to the requested resource is denied."
                    ),
                    "retryable": False,
                },
                ensure_ascii=False,
            )

            return

        # ----------------------------------------------------
        # Access Allowed
        # ----------------------------------------------------

        self.allowed_calls += 1

        print(f"[AUTHZ ALLOWED] {audit}")

        # 認可された場合だけ、次の Middleware または Tool 本体へ進む。
        await call_next()


# ============================================================
# Create Agent
# ============================================================

def create_agent(
    chat_client: OpenAIChatClient,
    principal: Principal,
    policy: AuthorizationPolicy,
) -> tuple[Agent, AuthorizationMiddleware]:

    # Agent ごとに Middleware と Tool のインスタンスを生成する。
    #
    # 今回は Middleware による認可の観察に集中するため、
    # Tool 本体には認可ロジックを実装しない。
    # 本番ではデータアクセス先でも認可が必要。

    @tool
    def get_stock(product_id: str) -> int:
        """Get the inventory quantity for a product ID."""

        quantity = STOCK[product_id]

        print(f"[TOOL] get_stock({product_id}) = {quantity}")

        return quantity

    @tool
    def get_price(product_id: str) -> int:
        """Get the unit price in JPY for a product ID."""

        price = PRICES[product_id]

        print(f"[TOOL] get_price({product_id}) = {price:,}")

        return price

    # Authorization Middleware
    middleware = AuthorizationMiddleware(
        principal=principal,
        policy=policy,
    )

    # Create Agent
    agent = Agent(
        client=chat_client,
        name="ProductAgent",
        instructions=(
            "Use the registered tools for all requested stock and price data. "
            "Attempt each requested lookup once, including the price lookups. "
            "If a tool returns ACCESS_DENIED, do not retry or use another source to obtain the denied data. "
            "Never guess missing values. "
            "Report successful results and denied lookups in Japanese."
        ),
        tools=[
            get_stock,
            get_price,
        ],
        middleware=[
            middleware,
        ],
        # Azure OpenAI サービス側の応答チェーンに依存せず、
        # ローカルで管理する会話履歴を使用する。
        default_options={
            "store": False,
        },
    )

    return agent, middleware


# ============================================================
# Main
# ============================================================

async def main():

    # OpenAI SDK で Azure OpenAI へ接続
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        # OpenAI SDK のクライアントを Agent Framework へ渡す
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        # 共通の認可ポリシーを生成する。
        policy = AuthorizationPolicy()

        task = (
            "商品 A001 と A002 について、"
            "get_stock を使ってそれぞれの在庫数を、"
            "get_price を使ってそれぞれの単価を取得してください。"
            "4件とも取得を試み、結果を表にまとめてください。"
        )

        principals = [
            Principal(
                user_id="alice",
                role="buyer",
            ),
            Principal(
                user_id="bob",
                role="viewer",
            ),
        ]

        # 同じ質問、同じ Tool、同じ認可ポリシーで、
        # 認証済みユーザーだけを変更する。
        for principal in principals:

            agent, middleware = create_agent(
                chat_client=chat_client,
                principal=principal,
                policy=policy,
            )

            print("\n" + "=" * 60)
            print(f"User: {principal.user_id}")
            print(f"Role: {principal.role}")
            print(f"Question: {task}")

            # ユーザーごとに新しい Agent を生成し、
            # 会話履歴を共有しない。
            result = await agent.run(task)

            print("\n=== Final Response ===")
            print(result.text)

            print("\n=== Authorization Summary ===")
            print(f"Allowed Calls: {middleware.allowed_calls}")
            print(f"Denied Calls: {middleware.denied_calls}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())