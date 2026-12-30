import asyncio
import json
import os
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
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


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str


# 学習用の模擬時計。LLM の応答時間に左右されず TTL を検証する。
# 本番のプロセス内 TTLには time.monotonic() などを使用する。
class DemoClock:
    def __init__(self):
        self.now = 0.0

    def advance(self, seconds: float) -> None:
        self.now += seconds
        print(f"[CLOCK] Advanced {seconds:g}s -> {self.now:g}s")


@dataclass
class CacheEntry:
    result: object
    expires_at: float


CacheKey = tuple[str, str, str, str]


class ToolCache:
    def __init__(self, clock: DemoClock, ttl: float):
        self.clock = clock
        self.ttl = ttl
        self.entries: dict[CacheKey, CacheEntry] = {}

    def get(self, key: CacheKey) -> CacheEntry | None:
        entry = self.entries.get(key)
        if entry is None:
            return None

        if self.clock.now >= entry.expires_at:
            del self.entries[key]
            print(f"[CACHE EXPIRED] {key}")
            return None

        return entry

    def put(self, key: CacheKey, result: object) -> None:
        self.entries[key] = CacheEntry(
            result=deepcopy(result),
            expires_at=self.clock.now + self.ttl,
        )

    def invalidate_product(self, product_id: str) -> None:
        # 商品の更新時には、全ユーザーの対象商品キャッシュを無効化する。
        keys = [
            key for key in self.entries
            if key[2:] == ("get_stock", product_id)
        ]
        for key in keys:
            del self.entries[key]
        print(f"[CACHE INVALIDATED] {product_id}: {len(keys)} entries")


class Inventory:
    def __init__(self):
        self.stock = {"A001": 12}
        self.calls = 0


class AuthorizationPolicy:
    def __init__(self):
        self.allowed_users = {"alice", "bob"}

    def is_allowed(
        self, principal: Principal, product_id: str | None
    ) -> bool:
        return (
            principal.user_id in self.allowed_users
            and principal.role == "viewer"
            and product_id == "A001"
        )


def get_product_id(context: FunctionInvocationContext) -> str | None:
    # キャッシュヒットでは Tool 本体の引数検証を通らないため、
    # 認可とキャッシュ検索の前に必要な形・型を検証する。
    args = context.arguments
    if (
        context.function.name == "get_stock"
        and isinstance(args, Mapping)
        and set(args) == {"product_id"}
        and isinstance(args["product_id"], str)
    ):
        return args["product_id"]
    return None


class AuthorizationMiddleware(FunctionMiddleware):
    def __init__(self, principal: Principal, policy: AuthorizationPolicy):
        self.principal = principal
        self.policy = policy

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        product_id = get_product_id(context)

        # 認可は毎回実行する。キャッシュされているデータでも例外にしない。
        if not self.policy.is_allowed(self.principal, product_id):
            print(f"[AUTHZ DENIED] {self.principal.user_id} | {product_id}")
            context.result = json.dumps({
                "success": False,
                "error_code": "ACCESS_DENIED",
                "retryable": False,
            })
            return

        print(f"[AUTHZ ALLOWED] {self.principal.user_id} | {product_id}")
        await call_next()


class CachingMiddleware(FunctionMiddleware):
    def __init__(self, principal: Principal, cache: ToolCache):
        self.principal = principal
        self.cache = cache
        self.hits = 0
        self.misses = 0

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        product_id = get_product_id(context)

        # 許可済みの読み取り専用 Tool だけをキャッシュ対象にする。
        if product_id != "A001":
            await call_next()
            return

        key = (
            self.principal.user_id,
            self.principal.role,
            context.function.name,
            product_id,
        )
        print(f"[CACHE KEY] {key}")

        entry = self.cache.get(key)
        if entry is not None:
            self.hits += 1
            print("[CACHE HIT] Skip actual Tool execution")

            # Tool の戻り値を再利用し、次の Middleware/Tool を呼ばない。(call_next()を呼び出さない)
            # Agent 全体は停止させず、モデルへ結果を返す。
            context.result = deepcopy(entry.result)
            return

        self.misses += 1
        print("[CACHE MISS]")
        await call_next()

        # この実験の Tool は成功時のみ数量を返し、失敗時は例外を送出する。
        # 例外の場合はここに到達しないため、エラーはキャッシュしない。
        if context.result is not None:
            self.cache.put(key, context.result)
            print(f"[CACHE STORED] TTL: {self.cache.ttl:g}s")


def create_agent(
    chat_client: OpenAIChatClient,
    principal: Principal,
    policy: AuthorizationPolicy,
    cache: ToolCache,
    inventory: Inventory,
) -> tuple[Agent, CachingMiddleware]:
    @tool
    def get_stock(product_id: str) -> int:
        """Get the inventory quantity for the specified product ID."""
        inventory.calls += 1
        quantity = inventory.stock[product_id]
        print(f"[TOOL] get_stock({product_id}) = {quantity}")
        return quantity

    authz = AuthorizationMiddleware(principal, policy)
    caching = CachingMiddleware(principal, cache)

    agent = Agent(
        client=chat_client,
        name="StockAgent",
        instructions=(
            "Use get_stock exactly once for every request. "
            "Report the tool result in Japanese. "
            "If access is denied, do not retry or guess."
        ),
        tools=[get_stock],

        # Authorization は Caching より先に登録する。
        # 順序が逆だと、キャッシュがヒットした場合に call_next() が呼び出されないため
        # 後続の Aurhorization Middleware がスキップされる可能性があるため。
        middleware=[authz, caching],
        default_options={"store": False},
    )
    return agent, caching


async def run_case(
    title: str,
    agent: Agent,
    caching: CachingMiddleware,
    inventory: Inventory,
) -> None:
    print("\n" + "=" * 60)
    print(f"Case: {title}")
    print(f"User: {caching.principal.user_id}")

    before = (caching.hits, caching.misses, inventory.calls)

    # Session を再利用せず、毎回新たな Tool Call を観察する。
    result = await agent.run(
        "商品A001の在庫数をget_stockで確認してください。"
    )

    print("\n=== Final Response ===")
    print(result.text)
    print("\n=== Execution Summary ===")
    print(f"Cache Hits: {caching.hits - before[0]}")
    print(f"Cache Misses: {caching.misses - before[1]}")
    print(f"Actual Tool Executions: {inventory.calls - before[2]}")


async def main():
    clock = DemoClock()
    cache = ToolCache(clock, ttl=30)
    inventory = Inventory()
    policy = AuthorizationPolicy()

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        alice, alice_cache = create_agent(
            chat_client, Principal("alice", "viewer"),
            policy, cache, inventory,
        )
        bob, bob_cache = create_agent(
            chat_client, Principal("bob", "viewer"),
            policy, cache, inventory,
        )

        await run_case("1: First request (miss)", alice, alice_cache, inventory)
        await run_case("2: Same request (hit)", alice, alice_cache, inventory)

        # 在庫を変更
        inventory.stock["A001"] = 9
        print("\n[INVENTORY UPDATE] A001 -> 9 (no invalidation)")
        await run_case("3: Stale cache (古いキャッシュ)", alice, alice_cache, inventory)

        cache.invalidate_product("A001")
        await run_case("4: Explicit invalidation (キャッシュのクリア)", alice, alice_cache, inventory)

        # 在庫を変更
        inventory.stock["A001"] = 8
        print("\n[INVENTORY UPDATE] A001 -> 8")
        clock.advance(31)
        await run_case("5: TTL expired", alice, alice_cache, inventory)

        await run_case("6: Different user", bob, bob_cache, inventory)

        # alice の有効なキャッシュが残ったままアクセス権を取り消す。
        policy.allowed_users.remove("alice")
        print("\n[POLICY UPDATE] alice's access revoked")
        await run_case("7: Authorization revoked", alice, alice_cache, inventory)

        print(f"\nTotal Actual Tool Executions: {inventory.calls}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
