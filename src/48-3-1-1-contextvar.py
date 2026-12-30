# ContextVar
#
# グローバル変数のようにさまざまな関数から参照できる一方で、実行コンテキストごとに異なる値を保持できる変数
# https://docs.python.org/3/library/contextvars.html
#  > This module provides APIs to manage, store, and access context-local state.
#
# set(value):   現在のコンテキストに値を設定する
# get():        現在のコンテキストの値を取得する
# reset(token): set()する前の状態に戻す
#
# [実行結果]
# (.venv) PS C:temp> python .\48-3-1-1-contextvar.py
# START: Alice
# START: Bob
# END: Alice
# END: Bob


import asyncio
from contextvars import ContextVar

current_user = ContextVar(
    "current_user",
    default=None,
)


async def process_request(user):
    token = current_user.set(user)

    try:
        print(f"START: {current_user.get()}")

        await asyncio.sleep(1)

        print(f"END: {current_user.get()}")

    finally:
        current_user.reset(token)


async def main():
    await asyncio.gather(
        process_request("Alice"),
        process_request("Bob"),
    )


if __name__ == "__main__":
    asyncio.run(main())