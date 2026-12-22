import asyncio
import json
import os
from collections.abc import Awaitable, Callable

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentContext,
    AgentLoopMiddleware,
    AgentMiddleware,
    AgentResponse,
    AgentSession,
    FunctionInvocationContext,
    FunctionMiddleware,
    TodoProvider,
    todos_remaining,
    todos_remaining_message,
    tool,
)
from agent_framework.openai import OpenAIChatClient


@tool
def get_stock(product_id: str) -> int:
    """Get the stock quantity for a product."""
    if product_id != "A001":
        raise ValueError("Unknown product")
    return 12


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    if product_id != "A001":
        raise ValueError("Unknown product")
    return 150_000


@tool
def calculate_total(unit_price: int, quantity: int) -> int:
    """Calculate the total purchase price in JPY."""
    return unit_price * quantity


async def show_todos(
    provider: TodoProvider,
    session: AgentSession,
) -> tuple[int, int]:
    # TodoStoreから実際の保存状態を読み込む。
    items = await provider.store.load_items(
        session,
        source_id=provider.source_id,
    )

    total = len(items)
    completed = sum(item.is_complete for item in items)

    for item in items:
        status = "DONE" if item.is_complete else "OPEN"
        print(f"  [{status}] #{item.id}: {item.title}")

    if not items:
        print("  (no todos)")

    print(f"  Completed: {completed}/{total}")

    return total, completed


class IterationLoggingMiddleware(AgentMiddleware):
    def __init__(self, provider: TodoProvider) -> None:
        self.provider = provider
        self.count = 0

    async def process(
        self,
        context: AgentContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1

        print(f"\n[ITERATION #{self.count}] START")

        if self.count > 1:
            print("[NEXT INPUT]")
            for message in context.messages:
                print(message.text)

        await call_next()

        print(f"[ITERATION #{self.count}] END")

        if isinstance(context.result, AgentResponse):
            print(context.result.text)

        print("[TODO STATE]")

        if context.session is not None:
            await show_todos(
                self.provider,
                context.session,
            )


class ToolLoggingMiddleware(FunctionMiddleware):
    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        print(
            f"[TOOL] {context.function.name} "
            f"{context.arguments}"
        )

        await call_next()


async def run_case(
    chat_client: OpenAIChatClient,
    *,
    enable_loop: bool,
) -> None:
    # ケースごとに独立したProvider、Middleware、Sessionを作る。
    todo_provider = TodoProvider()

    logger = IterationLoggingMiddleware(todo_provider)
    tool_logger = ToolLoggingMiddleware()

    # Framework標準のTodoベースの継続判定を生成する。
    todo_predicate = todos_remaining()

    async def should_continue(**kwargs) -> bool:
        # 判定自体はFramework標準の実装に委ねる。
        result = await todo_predicate(**kwargs)

        print(
            f"[PREDICATE] iteration={kwargs['iteration']}, "
            f"todos_remaining={result}"
        )

        return result

    middleware = [logger, tool_logger]

    if enable_loop:
        loop = AgentLoopMiddleware(
            should_continue,
            next_message=todos_remaining_message,
            max_iterations=5,
            inject_progress=False,
            return_final_only=True,
        )

        middleware.insert(0, loop)

    agent = Agent(
        client=chat_client,
        name="PurchasePlanningAgent",
        instructions=(
            "あなたは商品購入プランを作成するAgentです。"
            "初回の依頼を受けたら、在庫確認、単価取得、合計金額計算の"
            "3件のTodoをtodos_addで登録するだけにしてください。"
            "初回の回答では業務Toolを実行せず、計画を提示して終了してください。"
            "未完了Todoを知らせる次回の指示を受けたら、"
            "登録済みの未完了Todoのうち先頭の1件だけを実行してください。"
            "必要な業務Toolを呼び出して成功した後にのみ"
            "todos_completeでそのTodoを完了にしてください。"
            "同じTodoを再登録したり、未完了Todoを削除したりしないでください。"
            "未完了Todoが残っている場合は進捗を回答して、その反復を終了してください。"
            "3件とも完了した場合は、在庫数、単価、購入希望数、"
            "合計金額、在庫上の購入可否を日本語でまとめてください。"
            "Toolで取得または計算していない情報は推測しないでください。"
        ),
        tools=[
            get_stock,
            get_price,
            calculate_total,
        ],
        context_providers=[todo_provider],
        middleware=middleware,
        default_options={"store": False},
    )

    session = agent.create_session()

    task = (
        "商品A001のノートPCを10台購入したいです。\n"
        "1. get_stockで在庫を確認する。\n"
        "2. get_priceで単価を取得する。\n"
        "3. calculate_totalで10台分の合計金額を計算する。\n"
        "まず3件のTodoを登録して計画を提示してください。"
    )

    print("\n" + "=" * 60)
    print(f"AgentLoopMiddleware: {enable_loop}")
    print(f"Todo Store: {type(todo_provider.store).__name__}")
    print(f"Session ID: {session.session_id}")

    print("\n=== User Task ===")
    print(task)

    print("\n[APPLICATION] agent.run() START")

    result = await agent.run(task, session=session)

    print("\n[APPLICATION] agent.run() END")

    print("\n=== Final Response ===")
    print(result.text)

    print("\n=== Final Todo State ===")

    total, completed = await show_todos(
        todo_provider,
        session,
    )

    print("\n=== Todo Session State ===")

    print(json.dumps(
        session.state.get(todo_provider.source_id, {}),
        ensure_ascii=False,
        indent=2,
    ))

    print("\n=== Loop Summary ===")
    print("Application Agent Runs: 1")
    print(f"Agent Iterations: {logger.count}")
    print(f"Todo Count: {total}")
    print(f"Completed: {completed}")
    print(f"Remaining: {total - completed}")

    # 空リストは3件の作業を完遂したことを意味しない。
    if total == 3 and completed == 3:
        print("[STATUS] 3件のTodoが完了状態になりました。")
    else:
        print("[STATUS] 3件すべてのTodo完了は確認できませんでした。")


async def main() -> None:
    # OpenAI SDKでAzure OpenAI v1 APIへ接続する。
    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:

        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        await run_case(chat_client, enable_loop=False)
        await run_case(chat_client, enable_loop=True)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())