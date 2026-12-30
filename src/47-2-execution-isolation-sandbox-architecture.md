# Execution Isolation and Sandbox Architecture (概念学習のみ)

## 1. 学習目的

47-1では、Microsoft Agent Framework（MAF）のShell Toolを通じて、LLMが要求したコマンドをローカル環境で実行する仕組みを学習した。今回は、その実行環境をどのように隔離・制御するかを整理する。

- プロセス分離とセキュリティ上の隔離の違いを理解する。
- Agent HarnessとSandboxの責任分界点を明確にする。
- コンテナ、VM、MicroVMなどの実行環境を比較する。
- Local Shell、Hosted Shell、Managed Sandboxの違いを理解する。
- 実行環境を交換可能なコンポーネントとして設計する考え方を学ぶ。
- エンタープライズ用途における認証・認可、監査、状態管理、ライフサイクル管理を考慮する。

### 学習環境と検証範囲

| 項目 | 内容 |
|---|---|
| MAF Core | `agent-framework-core==1.26.0` |
| OpenAI Integration | `agent-framework-openai==1.18.2` |
| LLM接続 | Azure OpenAI v1 API / `AsyncOpenAI` / `OpenAIChatClient` |
| 47-1の実機検証 | Windows上の自作Local Shell Executor、承認、終了コード、Shell Tool入出力 |
| 47-2の範囲 | 概念およびアーキテクチャの整理。新規パッケージの導入や実際のSandboxの構築は行わない |

以降の製品・技術の説明は設計上の選択肢であり、すべてが固定バージョンのMAFで標準提供されていることを示すものではない。

## 2. 47-1で実装した実行環境

```text
Azure OpenAI / Responses API
         ↑↓
Windows Host OS
  └─ Python Application / MAF
       ├─ Agent Loop
       ├─ Tool Approval / Allowlist
       └─ Local Shell Executor
            └─ 子プロセス (subprocess.run)
                 ├─ OSの権限に基づくファイルアクセス
                 ├─ OSの権限に基づくネットワークアクセス
                 └─ CPU・メモリなどの利用
```

47-1では、次の制御をアプリケーション側に実装した。

| 制御 | 目的 | 制約・注意点 |
|---|---|---|
| Allowlist | 実行可能なコマンドを限定 | 実行環境そのものの隔離ではない |
| Human-in-the-loop | コマンド実行前に人間の判断を求める | 承認済みの処理にも最小権限を適用する必要がある |
| `shell=False` | OSシェルによるコマンド解釈を回避 | 実行プログラム自体の権限や機能は制限しない |
| Working Directory (`cwd`) | 初期作業ディレクトリを指定 | アクセス可能なファイルをそのディレクトリ内に限定する機能ではない |
| Environment Variables (`env`) | 子プロセスに引き継ぐ環境変数を限定 | 環境変数の制限だけでは他の経路による機密情報へのアクセスを防げない |
| Timeout | 実行時間の上限を設定 | CPU・メモリの上限や子孫プロセスの確実な停止は別途設計が必要 |

実機検証では、承認前・拒否時にプロセスが実行されないこと、承認後に固定されたコマンドが実行されることを確認した。また、`Content.from_shell_command_output()` により、実際のstdout、stderr、終了コードをResponses APIに正しく伝達できることを確認した。

47-1の実験で確認できたのは、許可された固定コマンドの実行制御である。OSレベルの隔離や任意の生成コードを安全に実行できることを検証したわけではない。

## 3. Execution Isolation：プロセス分離とセキュリティ上の隔離

**Process Isolation ≠ Security Isolation**

ここでいう通常のプロセス分離は、親プロセスと子プロセスが別々のアドレス空間などを持って動作することである。一方、Security Isolationは、それぞれの処理がアクセスできる資源や、他の処理・ホストに及ぼせる影響を意図的に制限することを指す。

同じユーザー権限で別プロセスを起動しただけでは、通常、元のユーザーがアクセス可能なファイル、ネットワーク、その他のOSリソースへのアクセスを完全に遮断できない。

### 隔離設計で考慮する対象

| 対象 | 制御の考え方 |
|---|---|
| ファイルシステム | 作業領域を限定し、必要な入力だけを提供する。不要な領域やホストの機密ファイルを公開しない |
| ネットワーク | 必要な通信だけを許可し、不要な送受信を制限する |
| 実行権限 | 専用の低権限IDなどを使用し、管理者権限を不要にする |
| 認証情報 | LLM接続用APIキーなどを隔離環境に不用意に渡さない |
| CPU・メモリ・ディスク | 資源上限を設定し、他のワークロードへの影響を抑える |
| プロセスのライフサイクル | タイムアウト、キャンセル、終了後のリソース解放を管理する |
| テナント間の境界 | 異なる利用者、組織、タスク間でデータや実行状態を不用意に共有しない |

現在のMAF公式ドキュメントにも、Local Shell Toolについて次の記述がある。

> LocalShellTool isn't a sandbox.

出典：[Microsoft Learn — Shell tools](https://learn.microsoft.com/en-us/agent-framework/integrations/by-component/tools/shell-tools)

## 4. HarnessとSandboxの責任分界点

| 比較項目 | Agent Harness | Sandbox |
|---|---|---|
| 主な目的 | Agentの実行を進行・制御する | 実行処理のアクセス範囲や影響範囲を制限する |
| 実行判断 | LLMの要求、ポリシー、承認に応じて処理を実行する | 実行環境の強制ポリシーに従い許可・拒否する |
| 主な機能 | Agent Loop、Planning、Tool Invocation、Session、Context、HITL | ファイル・ネットワーク・OS権限・リソース・テナントの隔離 |
| 制御の対象 | Agentの振る舞いと実行フロー | 実際に動作するプロセスとその実行環境 |
| 代表的な実現手段 | MAFのAgent、Middleware、Context Provider、Workflowなど | OSのセキュリティ機構、コンテナ、VM、MicroVMなど |

**何を実行してよいかを判断することと、実行された処理が何にアクセスできるかを制限することは別の役割である。**

ハーネスの実装にSandboxの利用や管理を含めることもできる。ただし、それぞれの責任を論理的に分けて設計することが重要である。指示文やLLMの判断だけをセキュリティ境界として扱わない。

## 5. Sandboxの実現方法

Sandboxは特定製品ではなく、実行処理を意図した境界内に隔離するための概念である。

```text
通常のプロセス       コンテナ             VM                 MicroVM
┌─────┐ ┌─────┐    ┌─────┐ ┌─────┐    ┌─────┐ ┌─────┐    ┌─────┐ ┌─────┐
│App A│ │App B│    │App A│ │App B│    │App A│ │App B│    │App A│ │App B│
└──┬──┘ └──┬──┘    │  A  │ │  B  │    │guest│ │guest│    │guest│ │guest│
   └──┬────┘       └──┬──┘ └──┬──┘    │ OS  │ │ OS  │    │ OS  │ │ OS  │
┌─────┴──────┐        └──┬────┘       └──┬──┘ └──┬──┘    └──┬──┘ └──┬──┘
│ Host OS    │     ┌─────┴─────┐          └──┬────┘          └──┬────┘
└────────────┘     │Shared kernel│    ┌─────┴─────┐      ┌─────┴─────┐
                   └────────────┘     │Hypervisor │      │Lightweight│
                                      └───────────┘      │    VMM    │
                                                         └───────────┘
```

| 比較項目 | 通常のプロセス | コンテナ | VM | MicroVM |
|---|---|---|---|---|
| OSカーネル | 共有 | 共有 | 独立したゲストOS | 独立したゲストOS |
| 主な分離手段 | OSのプロセス管理 | Namespace、cgroups等 | ハイパーバイザー | 軽量なVMM（Virtual Machine Monitor） |
| 起動時間の傾向 | 短い | 短い | 比較的長い | 短い |
| リソース消費の傾向 | 小 | 小 | 大 | 比較的小 |
| 隔離境界 | プロセス | OSレベル | 仮想マシン | 仮想マシン |
| 代表例 | Python `subprocess` | Docker | Hyper-V | Firecracker |

性能と隔離強度はあくまで一般的な傾向であり、具体的な実装、設定、脅威モデル、基盤によって異なる。通常のプロセスでも、OSのサンドボックス機構やアクセス制御を組み合わせてセキュリティ境界を構成できる。コンテナでも権限やマウントの設定次第ではホストへの影響を十分に制限できない。VMやMicroVMも絶対的な安全性を保証するものではない。

Docker公式ドキュメントには、コンテナ起動時の説明として以下の記述がある。

> a set of namespaces and control groups for the container

出典：[Docker Docs — Docker Engine security](https://docs.docker.com/engine/security/)

## 6. MAFとSandboxを組み合わせるアーキテクチャ

Agentを制御する環境（Control Plane）と、Agentが要求したコードを実際に実行する環境（Execution Plane）を分ける設計例を示す。

```mermaid
flowchart TD
    U[User / Client Application] <--> A
    subgraph CP[Trusted Control Plane]
        A[MAF Agent / Harness]
        A <--> L[LLM Client]
        A <--> B[Execution Broker / Authorization / Approval]
        A --> O[Observability / Audit]
    end
    L <--> M[Azure OpenAI]
    subgraph EP[Sandboxed Execution Plane]
        S1[Sandbox A / User A Task A]
        S2[Sandbox B / User B Task B]
    end
    B <-->|Controlled execution and results| S1
    B <-->|Controlled execution and results| S2
    B --> O
```

- Control Plane：Agent Loop、Planning、Session、Workflow、モデル呼び出し、認可、承認、監査を管理する。
- Execution Broker：信頼された側で実行要求の妥当性と権限を検証し、適切な隔離環境への実行を仲介する。
- Execution Plane：承認された処理を隔離された環境で実行する。実行環境自身のポリシーによってアクセス範囲・リソースを制限する。
- LLM接続用の秘密情報は可能な限りControl Plane側に保持し、実行に不要な資格情報をSandboxに渡さない。
- 実行結果や生成物も信頼境界を越えるデータとして検証し、外部コンテンツ内の指示をそのまま実行指示として扱わない。

これは設計例であり、MAFがこれらのControl Plane・Execution Planeの機能をすべて内蔵するという意味ではない。

## 7. 実行環境を交換可能にする

47-1では次のように自作の実行関数をShell Toolとして登録した。

```python
shell_tool = chat_client.get_shell_tool(
    func=executor.run_shell,
    name="run_shell",
    approval_mode="always_require",
)
```

同じインターフェースを満たすExecutorを用意すれば、Agentの周辺設計を維持しながら、実行環境を交換するアーキテクチャを構成できる。

```text
MAF Agent
   ↕
Shell Tool / Execution Interface
   ├─ Local Executor       → ローカルOS
   ├─ Container Executor   → OCIコンテナなど
   ├─ Remote VM Executor   → リモートVM
   └─ Managed Executor     → クラウドの隔離実行サービス
```

| Executor | 主な用途 | 運用上の考慮点 |
|---|---|---|
| Local Executor | 信頼済みの固定処理、開発・検証 | ホストOSの権限、ローカル情報へのアクセス |
| Container Executor | 一時的な処理、データ分析など | コンテナの権限、マウント、ネットワーク、カーネル共有 |
| Remote VM Executor | 独立した実行環境 | VMの作成・破棄、通信、認証、費用 |
| Managed Sandbox Executor | 動的なコード実行、マルチテナント用途 | サービスの隔離仕様、対応API、地域、費用、ライフサイクル |

交換時には、コマンドやコードの形式、承認、実行ID、stdout・stderr・終了状態、ファイル受け渡し、タイムアウト、キャンセル、エラー変換などの契約を揃える必要がある。共通インターフェースにできても、すべての機能が同等に交換可能とは限らない。

最新のMAF公式ドキュメントでは、`agent-framework-tools` パッケージの `LocalShellTool` と `DockerShellTool` も案内されている。これは最新ドキュメント上の選択肢として記録し、固定バージョンでの対応状況や追加パッケージの互換性は実機検証していない。本カリキュラムではパッケージを更新・追加せず、概念学習にとどめる。

出典：[Microsoft Learn — Shell tools](https://learn.microsoft.com/en-us/agent-framework/integrations/by-component/tools/shell-tools)

## 8. Local Shell、Hosted Shell、Managed Sandbox

### 8.1 OpenAI Hosted Shell

OpenAIの公式ドキュメントは、Shell Toolの実行形式として以下を挙げている。

> Hosted shell containers managed by OpenAI.

> A local shell runtime that you host and execute yourself.

出典：[OpenAI — Shell](https://developers.openai.com/api/docs/guides/tools-shell)

| 比較項目 | Local Shell | Hosted Shell (OpenAI) |
|---|---|---|
| LLMによる実行要求 | あり | あり |
| 実行主体 | アプリケーションが運用するランタイム | OpenAIが管理するランタイム |
| 実行環境の管理 | アプリケーション側 | サービス提供側 |
| セキュリティ設計 | 実行先の隔離、認可等を利用者が設計 | 提供される隔離・権限・ネットワーク等の仕様を確認して利用 |
| 47-1での検証 | 実施済み | 未実施 |

OpenAI APIのHosted Shell対応は、Azure OpenAIの現在のデプロイメントでの対応を保証するものではない。モデル、API、リージョン、機能の提供状況を個別に確認する必要がある。

### 8.2 Azure Container Apps Dynamic Sessions

Azure Container Apps Dynamic Sessionsは、隔離された実行環境を動的に利用するためのマネージドサービスの一例である。公式のCode Interpreter Sessionsドキュメントには以下の記載がある。

> Each code interpreter session is fully isolated by a Hyper-V boundary

出典：[Microsoft Learn — Serverless code interpreter sessions in Azure Container Apps](https://learn.microsoft.com/azure/container-apps/sessions-code-interpreter)

主な特性：

- セッション間およびホストとの隔離
- Hyper-Vによる隔離境界
- 事前に準備された実行環境のプール
- オンデマンドのセッション割り当て
- ネットワーク制御
- カスタムコンテナによる実行環境の構成

MAF側でAgentを制御し、別途実行要求を仲介してDynamic Sessionsを利用する設計が考えられる。今回の学習では実際のAzureリソース作成やMAFとの連携は行わない。

参考：[Dynamic sessions in Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/sessions) / [Custom container sessions](https://learn.microsoft.com/en-us/azure/container-apps/sessions-custom-container)

## 9. Sandboxのライフサイクル

| 段階 | 処理 |
|---|---|
| 1. Provision | 実行環境の作成・割り当て |
| 2. Configure | 実行ID、権限、リソース上限、許可されたネットワーク等を設定 |
| 3. Execute | 承認・認可された処理の実行 |
| 4. Collect | 実行結果、生成ファイル、監査記録を取得・検証 |
| 5. Destroy / Recycle | 隔離環境を破棄するか、次の利用に備えて確実に初期化する |

### AgentSessionとSandbox Sessionの違い

| セッション | 管理対象 | 管理主体 |
|---|---|---|
| MAF AgentSession | 会話履歴、Context、Providerの状態など | MAF / アプリケーション |
| Sandbox Session | 作業ファイル、プロセス、実行環境の状態など | 実行基盤 / アプリケーション |

これらは別々の状態である。次のような対応付けが考えられる。

- **Tool Call単位**：毎回新しい環境を作る。状態の共有を抑えやすいが、継続作業ではファイルの受け渡しが必要になる。
- **Task単位**：一連のタスク内で環境を再利用する。途中成果物を活用しやすいが、終了時の清掃が必要になる。
- **AgentSession単位**：複数のAgent Runをまたいで環境を維持する。継続作業に向くが、ユーザー・テナント境界や有効期限、状態の永続化を設計する必要がある。

AgentSessionの終了時にSandboxも終了するか、別のライフサイクルを持たせるかはアプリケーション側の設計事項となる。

## 10. エンタープライズ用途での考慮事項

| 観点 | 設計上の確認事項 |
|---|---|
| Identity / Authorization | 誰が誰の代理で、どの操作を要求しているか。実行に必要な権限を適切な範囲に限定しているか |
| Human-in-the-loop | 高リスクな操作を実行前に評価できるか。承認範囲と実際の操作が一致しているか |
| Isolation | 許可された操作でも、意図しないホストや他テナントへの影響を抑えられるか |
| Secret Management | 機密情報がログ、環境変数、作業ファイル、生成物へ不用意に伝播しないか |
| Resource Management | CPU、メモリ、ディスク、実行時間、並行実行数などの上限を管理できるか |
| Observability / Audit | ユーザー、Agent、Session、Tool Call、承認、実行環境、実行結果を相関付けて記録できるか |
| Data Lifecycle | 入力・出力・中間状態・チェックポイントの保存期間と削除方針が定義されているか |
| Failure / Cancellation | タイムアウト、キャンセル、部分成功、重複実行、リソース解放を扱えるか |
| Cost / Scalability | 起動時間、同時実行数、利用料金、アイドル環境の管理を考慮しているか |

承認拒否、実行失敗、タイムアウト、正常終了を別々の状態として管理する。47-1では承認拒否時にShell Toolの応答上の終了コードが0であっても、実際のプロセスは未実行だった。終了コードやLLMの最終回答だけではなく、実行側の事実と監査記録を確認することが重要である。

## 11. まとめ

| レイヤー | 責任 |
|---|---|
| LLM | 推論、実行要求の生成 |
| Harness | Agent Loop、Tool Invocation、実行フローと状態の管理 |
| Authorization | 実行要求に対する権限判断 |
| Human-in-the-loop | 人間による承認・拒否 |
| Sandbox | 実行処理のアクセス範囲と影響範囲の制限 |
| Observability | 実行過程の可視化・追跡 |
| Audit | 実行事実、承認、責任主体の記録 |

重要なのは、HarnessによってAgentの行動を制御することと、Sandboxによって実行の影響範囲を制限することを区別し、組み合わせることである。

**LLM、Harness、実行環境はそれぞれ交換可能なコンポーネントとして設計できるが、交換時には責任分界点、状態管理、拡張機能、セキュリティ、Observabilityに生じる差異を理解する必要がある。**

## 12. 参考情報

公式情報の確認日：2026-12-29。最新ドキュメントと学習用固定バージョンのAPIに差異がある可能性がある。

- [Microsoft Learn — Shell tools](https://learn.microsoft.com/en-us/agent-framework/integrations/by-component/tools/shell-tools)
- [Microsoft Agent Framework — OpenAI Chat Client（python-1.26.0）](https://github.com/microsoft/agent-framework/blob/python-1.26.0/python/packages/openai/agent_framework_openai/_chat_client.py)
- [Microsoft Agent Framework — Content（python-1.26.0）](https://github.com/microsoft/agent-framework/blob/python-1.26.0/python/packages/core/agent_framework/_types.py)
- [OpenAI API — Shell](https://developers.openai.com/api/docs/guides/tools-shell)
- [Docker Docs — Docker Engine security](https://docs.docker.com/engine/security/)
- [Microsoft Learn — Dynamic sessions in Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/sessions)
- [Microsoft Learn — Serverless code interpreter sessions](https://learn.microsoft.com/azure/container-apps/sessions-code-interpreter)
- [Microsoft Learn — Custom container sessions](https://learn.microsoft.com/en-us/azure/container-apps/sessions-custom-container)