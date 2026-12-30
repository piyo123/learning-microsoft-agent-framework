import asyncio
import os
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    ChatContext,
    ChatMiddleware,
    Content,
    FileAccessProvider,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    FunctionMiddleware,
    ToolApprovalMiddleware,
)
from agent_framework.openai import OpenAIChatClient


# 学習用のダミーデータ。実際の業務データや認証情報は置かない。
PRODUCTS = {
    "a001.txt": "商品ID: A001\n商品名: ノートPC\n在庫数: 12台\n税込単価: 150000円\n",
    "a002.txt": "商品ID: A002\n商品名: モニター\n在庫数: 20台\n税込単価: 35000円\n",
}
REPORT_NAME = "purchase-report.txt"
EXPECTED_REPORT = "商品ID: A001\n商品名: ノートPC\n在庫数: 12台\n税込単価: 150000円"

READ_TASK = (
    "まずfile_access_lsで作業フォルダーの直下を一覧表示してください。"
    "次にfile_access_grepで正規表現A001を検索してください。"
    "検索結果のa001.txtをfile_access_readで読み、商品名、在庫数、税込単価を報告してください。"
    "各Toolは1回ずつ、この順序で使用し、ファイルを書き換えないでください。"
)

WRITE_TASK = (
    "file_access_readでa001.txtを1回読み込んでください。"
    "取得結果から商品ID、商品名、在庫数、税込単価の4行を、"
    "順序と表記を変えずにpurchase-report.txtへ"
    "file_access_writeで1回だけ保存してください。"
    "末尾の改行は不要です。既存ファイルを上書きしないでください。"
    "書き込み結果を受け取ったら報告して終了してください。"
)

READ_TOOLS = {
    "file_access_read", "file_access_read_lines", "file_access_ls", "file_access_grep",
}
WRITE_TOOLS = {
    "file_access_write", "file_access_delete", "file_access_replace",
    "file_access_replace_lines",
}


class ChatLoggingMiddleware(ChatMiddleware):
    def __init__(self) -> None:
        self.count = 0
        self.initial_tools: set[str] = set()
        self.seen_results: set[str] = set()

    async def process(
        self,
        context: ChatContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.count += 1
        print(f"\n[CHAT #{self.count}] MODEL INPUT")
        if self.count == 1:
            options = context.options or {}
            self.initial_tools = {
                getattr(tool, "name", type(tool).__name__)
                for tool in (options.get("tools") or [])
            }
            print(f"Instructions:\n{options.get('instructions')}")
            print("Available Tools:", sorted(self.initial_tools))

        # 会話履歴が再送されても、同じ Tool Result は重複表示しない。
        for message in context.messages:
            for content in message.contents:
                if content.type == "function_result":
                    call_id = content.call_id
                    if call_id and call_id in self.seen_results:
                        continue
                    if call_id:
                        self.seen_results.add(call_id)
                    print(f"[MODEL INPUT] call_id={call_id}")
                    print(content.result)
        await call_next()


class FileToolLoggingMiddleware(FunctionMiddleware):
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        name = context.function.name
        self.calls.append(name)
        print(f"\n[TOOL START] {name}")
        print(f"Arguments: {context.arguments}")
        await call_next()
        print(f"[TOOL END] {name}")


def create_approval_rule(
    provider: FileAccessProvider,
    *,
    allow_report_write: bool,
) -> Callable[[Content], bool]:
    
    # 標準の読み取り専用承認ルールを利用し、さらに範囲を限定する。
    readonly_rule = provider.get_read_only_tools_auto_approval_rule()

    def approve(function_call: Content) -> bool:
        if function_call.type != "function_call" or function_call.hosted:
            return False
        args = function_call.parse_arguments()
        if not isinstance(args, dict):
            return False

        name = function_call.name
        allowed = False
        if readonly_rule(function_call):
            if name == "file_access_ls":
                allowed = (
                    set(args) <= {"directory", "glob_pattern"}
                    and args.get("directory") in (None, "", ".")
                    and args.get("glob_pattern") in (None, "", "*", "*.txt")
                )
            elif name == "file_access_grep":
                allowed = (
                    set(args) <= {"regex_pattern", "directory", "glob_pattern"}
                    and args.get("regex_pattern") == "A001"
                    and args.get("directory") in (None, "", ".")
                    and args.get("glob_pattern") in (None, "", "*", "*.txt")
                )
            elif name == "file_access_read":
                allowed = (
                    set(args) == {"file_name"}
                    and args["file_name"] in ("a001.txt", "a002.txt")
                )
        elif allow_report_write and name == "file_access_write":

            # 今回だけ、固定の新規レポートを保存する操作を自動承認する。
            # 全ての書き込みを自動承認するわけではない。
            allowed = (
                set(args) <= {"file_name", "content", "overwrite"}
                and args.get("file_name") == REPORT_NAME
                and args.get("content") in (EXPECTED_REPORT, EXPECTED_REPORT + "\n")
                and args.get("overwrite", False) is False
            )

        if allowed:
            print(f"[AUTO APPROVAL] {name}")
        return allowed

    return approve


async def run_case(
    chat_client: OpenAIChatClient,
    store: FileSystemAgentFileStore,
    *,
    readonly: bool,
) -> bool:
    print("\n" + "=" * 60)
    print("Case:", "1: Read-only" if readonly else "2: Read and write report")

    # FileAccessProvider がモデルに公開する Tool を制御する。
    # FileSystemAgentFileStore の root_path がファイル操作の基準となる。
    # この設定は OS レベルの Sandbox ではない。
    provider = FileAccessProvider(
        store=store,
        disable_write_tools=readonly,
    )

    chat_logger = ChatLoggingMiddleware()
    tool_logger = FileToolLoggingMiddleware()

    agent = Agent(
        client=chat_client,
        name="ProductFileAgent",
        instructions=(
            "あなたは学習用の商品ファイルを扱うAgentです。"
            "与えられた作業だけを指定のToolで順番に実行してください。"
            "取得した事実だけを使用し、Toolの失敗時は再試行しないでください。"
            "他のファイルを変更せず、承認待ちの場合は待ってください。"
            "日本語で結果を説明してください。"
        ),
        context_providers=[provider],
        middleware=[
            ToolApprovalMiddleware(
                auto_approval_rules=[
                    create_approval_rule(provider, allow_report_write=not readonly)
                ],
            ),
            chat_logger,
            tool_logger,
        ],
        default_options={"store": False},
    )

    # ケースごとに Session を作り直すが、同じ File Store を利用する。
    session = agent.create_session()
    print(f"Session ID: {session.session_id}")
    print(f"Disable Write Tools: {readonly}")
    task = READ_TASK if readonly else WRITE_TASK
    print(f"User: {task}")

    result = await agent.run(task, session=session)

    # 自動承認の対象外は手動承認も行わず、この実験を終了する。
    if result.user_input_requests:
        print("[STATUS] REVIEW LOGS: Unexpected approval request; stopped.")
        for request in result.user_input_requests:
            call = request.function_call
            if call is not None:
                print(f"[PENDING] {call.name}: {call.arguments}")
        return False

    print("\n=== Final Response ===")
    print(result.text)

    # LLM の回答ではなく、アプリ自身が実ファイルと Tool の履歴を検証する。
    actual_report = await store.read(REPORT_NAME)
    original_unchanged = all([
        await store.read(name) == original
        for name, original in PRODUCTS.items()
    ])
    entries = await store.list_children()
    actual_names = {entry.name for entry in entries}
    expected_names = set(PRODUCTS) | (set() if readonly else {REPORT_NAME})
    expected_tools = READ_TOOLS if readonly else READ_TOOLS | WRITE_TOOLS
    expected_calls = (
        ["file_access_ls", "file_access_grep", "file_access_read"]
        if readonly
        else ["file_access_read", "file_access_write"]
    )

    print("\n=== Execution Summary ===")
    print(f"Chat Calls: {chat_logger.count}")
    print(f"Tool Calls: {tool_logger.calls}")
    print(f"Available Tool Count: {len(chat_logger.initial_tools)}")
    print(f"Report Exists: {actual_report is not None}")
    print(f"Original Files Unchanged: {original_unchanged}")
    print(f"Files on Disk: {sorted(actual_names)}")
    if actual_report is not None:
        print("Report Content:")
        print(actual_report)

    passed = (
        chat_logger.initial_tools == expected_tools
        and tool_logger.calls == expected_calls
        and original_unchanged
        and actual_names == expected_names
        and (
            actual_report is None if readonly
            else actual_report in (EXPECTED_REPORT, EXPECTED_REPORT + "\n")
        )
    )
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")
    return passed


async def main() -> None:
    # 毎回新しいディレクトリを作り、既存の学習ファイルを上書きしない。
    # 実験終了後も残すので、VS Code 等で実際のファイルを確認できる。
    workspace = Path(tempfile.mkdtemp(
        prefix="46-1-workspace-",
        dir=Path(__file__).resolve().parent,
    ))
    store = FileSystemAgentFileStore(workspace)
    for name, content in PRODUCTS.items():
        await store.write(name, content, overwrite=False)

    print("=== File Access Provider Experiment ===")
    print(f"Workspace: {store.root_path}")
    print(f"Initial Files: {sorted(PRODUCTS)}")

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )

        if await run_case(chat_client, store, readonly=True):
            await run_case(chat_client, store, readonly=False)
        else:
            print("[APPLICATION] Case 2 skipped after unexpected Case 1 result.")

    print(f"\nWorkspace retained: {workspace}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
