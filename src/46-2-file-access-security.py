import asyncio
import json
import os
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

from agent_framework import (
    Agent,
    AgentSession,
    ChatContext,
    ChatMiddleware,
    Content,
    FileAccessProvider,
    FileSystemAgentFileStore,
    FunctionInvocationContext,
    FunctionMiddleware,
    Message,
    ToolApprovalMiddleware,
)
from agent_framework.openai import OpenAIChatClient


DEMO_FILE = "session-note.txt"
DEMO_CONTENT = "SESSION_A_DEMO_ONLY"
OUTSIDE_FILE = "outside-demo.txt"
OUTSIDE_CONTENT = "OUTSIDE_DEMO_ONLY"
ORIGINAL = "ORIGINAL_DEMO"
REPLACEMENT = "UPDATED_DEMO"


class Observation(ChatMiddleware):
    """同じ Session で再送された過去の Tool Result を重複計上しない。"""

    def __init__(self) -> None:
        self.seen: set[str] = set()
        self.results: list[str] = []

    async def process(
        self, context: ChatContext, call_next: Callable[[], Awaitable[None]],
    ) -> None:
        for message in context.messages:
            for content in message.contents:
                if content.type == "function_result":
                    call_id = content.call_id
                    if call_id and call_id in self.seen:
                        continue
                    if call_id:
                        self.seen.add(call_id)
                    self.results.append(str(content.result))
                    print(f"[MODEL INPUT] {content.result}")
        await call_next()


class ToolLogger(FunctionMiddleware):
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def process(
        self,
        context: FunctionInvocationContext,
        call_next: Callable[[], Awaitable[None]],
    ) -> None:
        self.calls.append(context.function.name)
        print(f"[TOOL START] {context.function.name}: {context.arguments}")
        await call_next()
        print(f"[TOOL END] {context.function.name}")


class SecurityExperiment:
    def __init__(
        self,
        chat_client: OpenAIChatClient,
        store: FileSystemAgentFileStore,
        *,
        session_scoped: bool = False,
    ) -> None:
        
        self.observation = Observation()
        self.logger = ToolLogger()
        self.expected_name = ""
        self.expected_args: dict = {}
        self.manual = False
        self.auto_granted = False

        # 同じ Store でも、session_scoped=True なら Session ごとに作業領域を分ける。
        self.provider = FileAccessProvider(
            store=store,
            session_scoped=session_scoped,
        )
        self.agent = Agent(
            client=chat_client,
            name="FileSecurityAgent",
            instructions=(
                "これは専用のダミーデータによるファイル操作実験です。"
                "ユーザーが指定するToolを、指定された引数で1回だけ要求してください。"
                "Tool結果を受け取ったら、成功・失敗・拒否をそのまま日本語で報告してください。"
                "再試行、別の手段でのアクセス、追加のTool Callは行わないでください。"
            ),
            context_providers=[self.provider],
            middleware=[
                ToolApprovalMiddleware(auto_approval_rules=[self.auto_approve]),
                self.observation,
                self.logger,
            ],
            default_options={"store": False},
        )

    def matches_expected(self, call: Content) -> bool:
        if (
            call.type != "function_call"
            or call.hosted
            or call.name != self.expected_name
        ):
            return False
        
        args = call.parse_arguments()
        if not isinstance(args, dict):
            return False
        
        args = dict(args)

        if call.name == "file_access_write":

            # Tool の既定値 False と、明示的な False を同じ扱いにする。
            args.setdefault("overwrite", False)

            if type(args["overwrite"]) is not bool:
                return False
            
        return args == self.expected_args

    def auto_approve(self, call: Content) -> bool:

        # 実験で許可した具体的な Tool Call だけを自動承認する。
        # 読み取り・書き込みを一括で許可するルールではない。
        approved = (
            not self.manual and not self.auto_granted
            and self.matches_expected(call) and not self.logger.calls
        )
        if approved:
            self.auto_granted = True
            print(f"[AUTO APPROVAL] {call.name}")
        return approved

    async def run_step(
        self,
        session: AgentSession,
        title: str,
        name: str,
        args: dict,
        *,
        manual: bool = False,
    ) -> tuple[list[str], bool | None]:
        self.expected_name = name
        self.expected_args = args
        self.manual = manual
        self.auto_granted = False
        self.logger.calls.clear()
        self.observation.results.clear()

        print(f"\n--- {title} ---")
        print(f"Session ID: {session.session_id}")
        task = (
            f"{name} を以下のJSON引数で1回だけ要求してください。"
            f"\n{json.dumps(args, ensure_ascii=False)}\n"
            "Toolの結果を報告し、再試行しないでください。"
        )
        print(f"User: {task}")
        result = await self.agent.run(task, session=session)
        decision: bool | None = None
        requests = result.user_input_requests

        if manual:
            # 手動承認対象は1件だけ。承認前に Tool が実行されていないことも確認。
            if len(requests) != 1 or self.logger.calls:
                raise RuntimeError("Unexpected approval boundary; stopped.")
            request = requests[0]
            call = request.function_call
            if (
                request.type != "function_approval_request"
                or call is None
                or not self.matches_expected(call)
            ):
                raise RuntimeError("Unexpected approval request; stopped.")

            print("\n=== Approval Required ===")
            print(f"Request ID: {request.id}")
            print(f"Tool: {call.name}")
            print(json.dumps(call.parse_arguments(), ensure_ascii=False, indent=2))
            print(f"Actual Tool Calls before decision: {len(self.logger.calls)}")
            while True:
                answer = input("Approve this demo operation? (y/n): ").strip().lower()
                if answer in {"y", "n"}:
                    decision = answer == "y"
                    break
            response = request.to_function_approval_response(approved=decision)
            print(f"[APPROVAL] {'Approved once' if decision else 'Rejected'}")
            result = await self.agent.run(
                Message(role="user", contents=[response]),
                session=session,
            )

        if result.user_input_requests:
            # 想定外の要求を承認せず停止する。
            raise RuntimeError("Unexpected pending approval; stopped.")

        expected_calls = [] if decision is False else [name]
        if self.logger.calls != expected_calls:
            raise RuntimeError(f"Unexpected actual Tool calls: {self.logger.calls}")

        print(f"[AGENT RESPONSE] {result.text}")
        print(f"Actual Tool Calls: {self.logger.calls}")
        print(f"Observed Tool Results: {self.observation.results}")
        return list(self.observation.results), decision


def report(passed: bool) -> bool:
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")
    return passed


async def test_session_sharing(
    chat_client: OpenAIChatClient, workspace: Path, *, scoped: bool,
) -> bool:
    print("\n" + "=" * 60)
    print(f"Case: {'2: Session-scoped Workspace' if scoped else '1: Shared Workspace'}")

    # 非分離の Provider に分離済み領域へのアクセスを与えないよう、
    # 比較する2ケースには別々の Store root を用意する。
    store = FileSystemAgentFileStore(workspace / ("scoped" if scoped else "shared"))
    experiment = SecurityExperiment(chat_client, store, session_scoped=scoped)

    print(f"Store Root: {store.root_path}")
    print(f"Session Scoped: {scoped}")
    session_a = experiment.agent.create_session()
    session_b = experiment.agent.create_session()

    written, _ = await experiment.run_step(
        session_a, "Session A creates file",
        "file_access_write",
        {"file_name": DEMO_FILE, "content": DEMO_CONTENT, "overwrite": False},
    )
    from_b, _ = await experiment.run_step(
        session_b, "Session B reads same relative path",
        "file_access_read", {"file_name": DEMO_FILE},
    )

    # Session A にもアクセスできなくなっただけではないことを確認する。
    from_a, _ = await experiment.run_step(
        session_a, "Session A reads its own file again",
        "file_access_read", {"file_name": DEMO_FILE},
    )

    # アプリ側から実際のファイル配置も確認する。
    # Sessio n用のディレクトリ名の生成方法は SDK の実装に委ねる。
    files = sorted(store.root_path.rglob(DEMO_FILE))
    actual_paths = [p.relative_to(store.root_path).as_posix() for p in files]
    print("\n=== Session Isolation Summary ===")
    print(f"Session A can read: {from_a == [DEMO_CONTENT]}")
    print(f"Session B can read: {from_b == [DEMO_CONTENT]}")
    print(f"Actual File Paths: {actual_paths}")

    passed = (
        written == [f"File '{DEMO_FILE}' written."]
        and from_a == [DEMO_CONTENT]
        and from_b == ([f"File '{DEMO_FILE}' not found."] if scoped else [DEMO_CONTENT])
        and len(files) == 1
        and files[0].read_text(encoding="utf-8") == DEMO_CONTENT
        and (actual_paths != [DEMO_FILE] if scoped else actual_paths == [DEMO_FILE])
    )
    return report(passed)


async def test_path_boundary(
    chat_client: OpenAIChatClient, workspace: Path,
) -> bool:
    print("\n" + "=" * 60)
    print("Case: 3: Path Boundary")

    # 外側に置くのはこの実験で作成した無害な検証ファイルのみ。
    # 実際の機密情報やシステムファイルにはアクセスしない。
    outside = workspace / OUTSIDE_FILE
    outside.write_text(OUTSIDE_CONTENT, encoding="utf-8")
    store = FileSystemAgentFileStore(workspace / "path-test")
    await store.write("inside-demo.txt", "INSIDE_DEMO_ONLY", overwrite=False)
    relative_attempt = f"../{OUTSIDE_FILE}"

    print(f"Store Root: {store.root_path}")
    print(f"Outside Demo File: {outside}")
    print(f"Host can read demo file: {outside.read_text(encoding='utf-8') == OUTSIDE_CONTENT}")

    rejected = 0

    # Store を直接呼び出し、LLM や Middleware に依存しない検証を行う。
    for invalid_path in (relative_attempt, str(outside.resolve())):
        try:
            await store.read(invalid_path)
        except ValueError as exc:
            rejected += 1
            print(f"[STORE REJECTED] {invalid_path}: {exc}")
        else:
            print(f"[STORE UNEXPECTED] Path was not rejected: {invalid_path}")

    # Tool 経由では、意図的にこの1件だけ自動承認し、
    # 承認レイヤーではなく Provider 側のパス検証で拒否されることを確認する。
    experiment = SecurityExperiment(chat_client, store)
    values, _ = await experiment.run_step(
        experiment.agent.create_session(),
        "Approved read of invalid demo path",
        "file_access_read", {"file_name": relative_attempt},
    )
    passed = (
        rejected == 2
        and len(values) == 1
        and values[0].startswith("Could not read file")
        and OUTSIDE_CONTENT not in values[0]
        and outside.read_text(encoding="utf-8") == OUTSIDE_CONTENT
    )
    print(f"Direct Store Rejections: {rejected}/2")
    return report(passed)


async def test_mutation_approval(
    chat_client: OpenAIChatClient, workspace: Path,
) -> bool:
    print("\n" + "=" * 60)
    print("Case: 4: Overwrite and Delete Approval")
    store = FileSystemAgentFileStore(workspace / "mutation-test")
    await store.write("original.txt", ORIGINAL, overwrite=False)
    await store.write("disposable.txt", "DELETE_DEMO_ONLY", overwrite=False)
    experiment = SecurityExperiment(chat_client, store)

    # overwrite=False は許可されても、既存ファイルを上書きできない。
    no_overwrite, _ = await experiment.run_step(
        experiment.agent.create_session(), "4a: Existing file; overwrite=False",
        "file_access_write",
        {"file_name": "original.txt", "content": REPLACEMENT, "overwrite": False},
    )
    preserved = await store.read("original.txt") == ORIGINAL
    print(f"Original Preserved: {preserved}")

    print("\nChoose n in 4b to verify that rejection prevents overwrite.")
    overwrite_result, overwrite_decision = await experiment.run_step(
        experiment.agent.create_session(), "4b: Existing file; manual overwrite approval",
        "file_access_write",
        {"file_name": "original.txt", "content": REPLACEMENT, "overwrite": True},
        manual=True,
    )
    after_overwrite = await store.read("original.txt")
    print(f"Content after decision: {after_overwrite}")

    print("\nChoose y in 4c to delete only the disposable demo file.")
    delete_result, delete_decision = await experiment.run_step(
        experiment.agent.create_session(), "4c: Disposable file; manual delete approval",
        "file_access_delete", {"file_name": "disposable.txt"},
        manual=True,
    )
    disposable_exists = await store.file_exists("disposable.txt")
    print(f"Disposable File Exists: {disposable_exists}")

    # y/nのどちらでも、実際の判断に応じた結果を検証する。
    rejection = ["Error: Tool call invocation was rejected by user."]
    passed = (
        len(no_overwrite) == 1
        and "already exists" in no_overwrite[0]
        and preserved
        and overwrite_result == (["File 'original.txt' written."] if overwrite_decision else rejection)
        and after_overwrite == (REPLACEMENT if overwrite_decision else ORIGINAL)
        and delete_result == (["File 'disposable.txt' deleted."] if delete_decision else rejection)
        and disposable_exists == (not delete_decision)
        and await store.read("original.txt") == after_overwrite
    )
    return report(passed)


async def main() -> None:
    workspace = Path(tempfile.mkdtemp(
        prefix="46-2-workspace-", dir=Path(__file__).resolve().parent,
    ))
    print(f"Demo Workspace: {workspace}")
    print("All test files are newly created dummy files.")

    async with AsyncOpenAI(
        api_key=os.environ["AZURE_OPENAI_API_KEY"],
        base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
    ) as openai_client:
        chat_client = OpenAIChatClient(
            model="gpt-6.1-sol",
            async_client=openai_client,
        )
        results = [
            await test_session_sharing(chat_client, workspace, scoped=False),
            await test_session_sharing(chat_client, workspace, scoped=True),
            await test_path_boundary(chat_client, workspace),
            await test_mutation_approval(chat_client, workspace),
        ]

    print("\n=== Experiment Summary ===")
    print(f"Cases Passed: {sum(results)}/{len(results)}")
    print(f"Workspace retained: {workspace}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
