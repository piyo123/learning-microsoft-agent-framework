import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI
from agent_framework import Agent, Content, Message
from agent_framework.openai import OpenAIChatClient


READ_COMMAND = "python demo_command.py inventory"
FAIL_COMMAND = "python demo_command.py fail"

# モデルに任意の Python コードや OS コマンドを実行させない。
# アプリケーションが用意した固定スクリプトのみ実行する。
DEMO_SCRIPT = '''import sys
from pathlib import Path

if sys.argv[1:] == ["inventory"]:
    print(Path("inventory.txt").read_text(encoding="utf-8"), end="")
elif sys.argv[1:] == ["fail"]:
    print("SIMULATED_ERROR", file=sys.stderr)
    sys.exit(7)
else:
    sys.exit(2)
'''


class DemoShellExecutor:
    def __init__(self, workspace: Path, expected_command: str) -> None:
        self.workspace = workspace
        self.expected_command = expected_command
        self.invocations = 0
        self.executions = 0
        self.results: list[dict[str, Any]] = []

    async def run(self, command: str) -> dict[str, Any]:
        """Run one approved demo command. Only two exact commands are supported."""
        self.invocations += 1

        # 承認とは別に実行側で検証。2回目以降も拒否する。
        allowed = {READ_COMMAND: "inventory", FAIL_COMMAND: "fail"}
        
        if (
            self.invocations != 1
            or command != self.expected_command
            or command not in allowed
        ):
            print("[EXECUTOR DENIED] Command not allowed")
            return {"stdout": "", "stderr": "Command denied by application policy.",
                    "exit_code": 126, "timed_out": False}

        # command 文字列をシェルに渡さず、固定の引数リストに変換する。
        argv = [sys.executable, "-I", "-S", "-X", "utf8",
                str(self.workspace / "demo_command.py"), allowed[command]]
        
        # Azure OpenAI のキーなど親プロセスの環境変数を引き継がない。
        env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP")
               if key in os.environ}
        
        self.executions += 1
        
        print(f"[PROCESS START] {command}")
        print(f"[PROCESS CWD] {self.workspace}")

        try:
            completed = await asyncio.to_thread(
                subprocess.run, argv, cwd=self.workspace, env=env,
                shell=False, stdin=subprocess.DEVNULL, capture_output=True,
                encoding="utf-8", errors="replace", timeout=10, check=False,
            )

            result = {"stdout": completed.stdout, "stderr": completed.stderr,
                      "exit_code": completed.returncode, "timed_out": False}
        
        except subprocess.TimeoutExpired:
            result = {"stdout": "", "stderr": "Demo process timed out.", "timed_out": True}
        
        except OSError:
            result = {"stdout": "", "stderr": "Could not start demo process.",
                      "exit_code": 1, "timed_out": False}
        
        self.results.append(result)

        print("[PROCESS RESULT]")
        print(json.dumps(result, ensure_ascii=False, indent=2))

        return result

    async def run_shell(self, command: str) -> Content:
        result = await self.run(command)

        return Content.from_shell_command_output(
            stdout=result["stdout"],
            stderr=result["stderr"],
            exit_code=result.get("exit_code"),
            timed_out=result["timed_out"],
        )


async def log_request(request: httpx.Request) -> None:

    # HTTP ヘッダー・API キー・一般の会話本文は表示しない。
    try:
        body = json.loads(await request.aread())
    except (ValueError, TypeError):
        return
    if not isinstance(body, dict):
        return
    
    print("[HTTP REQUEST]", request.method)
    
    for tool in body.get("tools") or []:
        if isinstance(tool, dict):
            print(f"  Tool type: {tool.get('type')}, environment: {tool.get('environment')}")
    
    items = body.get("input") or []
    
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                print(f"  Input type: {item.get('type', 'message')}")
                if item.get("type") in {"shell_call_output", "local_shell_call_output"}:
                    print("  Shell output:", json.dumps(item.get("output"), ensure_ascii=False))


async def run_case(chat_client: OpenAIChatClient, 
                   workspace: Path, 
                   title: str,
                   command: str, 
                   expected_approval: bool, 
                   expected_exit: int) -> bool:
    
    print("\n" + "=" * 60)
    print(f"Case: {title}")

    executor = DemoShellExecutor(workspace, command)

    # Responses API に通常の Function Tool ではなく、local shell として登録する。
    shell_tool = chat_client.get_shell_tool(
        func=executor.run_shell,
        name="run_shell",
        approval_mode="always_require",
    )

    agent = Agent(
        client=chat_client,
        name="ShellDemoAgent",
        instructions=(
            "これはアプリケーションが用意したダミーデータによる実験です。"
            "指定されたコマンドをShell Toolで正確に1回だけ要求してください。"
            "別コマンド、追加コマンド、再試行は行わないでください。"
            "承認が必要なら待ち、実行後はstdout、stderr、終了コードを日本語で報告してください。"
            "承認が拒否された場合は実行されなかったと報告してください。"
        ),
        tools=[shell_tool],
        default_options={"store": False},
    )

    session = agent.create_session()
    
    task = f"Shell Toolで次のコマンドを1回だけ実行してください：{command}"
    
    print(f"Session ID: {session.session_id}\nUser: {task}")
    
    result = await agent.run(task, session=session)
    
    requests = result.user_input_requests
    
    print(f"[APPROVAL BOUNDARY] Pending: {len(requests)}")
    print(f"Process executions before approval: {executor.executions}")
    
    if len(requests) != 1 or executor.invocations != 0:
        print("[STATUS] REVIEW LOGS: Expected one approval request before execution.")
        return False
    
    request = requests[0]
    
    call = request.function_call
    
    if (request.type != "function_approval_request" or call is None
            or call.name != "run_shell" or call.hosted
            or call.parse_arguments() != {"command": command}):
    
        print("[STATUS] STOP: Unexpected command or approval request. Nothing approved.")
        return False
    
    print(f"Request ID: {request.id}")
    print(f"Tool: {call.name}")
    print(json.dumps(call.parse_arguments(), ensure_ascii=False, indent=2))
    
    while True:
        answer = (await asyncio.to_thread(input, "Approve this demo command? (y/n): ")).strip().lower()
        if answer in {"y", "n"}:
            break
    
    approved = answer == "y"
    
    print(f"[APPROVAL] {'Approved once' if approved else 'Rejected'}")
    
    response = request.to_function_approval_response(approved=approved)
    result = await agent.run(Message(role="user", contents=[response]), session=session)
    
    print("\n=== Final Agent Response ===")
    print(result.text)
    print("\n=== Execution Summary ===")
    print(f"Executor Invocations: {executor.invocations}")
    print(f"Actual Process Executions: {executor.executions}")
    print(f"Remaining Approval Requests: {len(result.user_input_requests)}")
    
    if approved:
        passed = (executor.executions == 1 and executor.invocations == 1
                  and len(executor.results) == 1
                  and executor.results[0].get("exit_code") == expected_exit
                  and not executor.results[0].get("timed_out"))
    else:
        passed = executor.executions == 0 and executor.invocations == 0
    
    passed = passed and approved == expected_approval and not result.user_input_requests
    print(f"[STATUS] {'PASS' if passed else 'REVIEW LOGS'}")
    
    return passed


async def main() -> None:
    workspace = Path(tempfile.mkdtemp(prefix="47-1-workspace-", dir=Path(__file__).resolve().parent))

    (workspace / "inventory.txt").write_text("A001: 12\nA002: 20\n", encoding="utf-8")
    (workspace / "demo_command.py").write_text(DEMO_SCRIPT, encoding="utf-8")
    
    print("=== Local Shell Tool Experiment ===")
    print(f"Workspace: {workspace}")
    print("Only application-defined dummy commands can execute.")
    
    # Agentを介さず、実行側の拒否条件だけを確認する。プロセスは起動しない。
    guard = DemoShellExecutor(workspace, READ_COMMAND)
    denied = await guard.run("echo NOT_ALLOWLISTED")
    guard_passed = denied.get("exit_code") == 126 and guard.executions == 0
    
    print(f"[EXECUTOR GUARD] {'PASS' if guard_passed else 'FAIL'}")
    
    async with httpx.AsyncClient(event_hooks={"request": [log_request]}) as http_client:
        async with AsyncOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
            http_client=http_client,
        ) as openai_client:
            
            chat_client = OpenAIChatClient(model="gpt-6.1-sol", async_client=openai_client)
            results = [
                await run_case(chat_client, workspace, "1: Successful command (choose y)", READ_COMMAND, True, 0),
                await run_case(chat_client, workspace, "2: Nonzero exit (choose y)", FAIL_COMMAND, True, 7),
                await run_case(chat_client, workspace, "3: Reject command (choose n)", READ_COMMAND, False, 0),
            ]

    print("\n=== Experiment Summary ===")
    print(f"Cases Passed: {sum(results)}/3")
    print(f"Executor Guard: {guard_passed}")
    print(f"Workspace retained: {workspace}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
