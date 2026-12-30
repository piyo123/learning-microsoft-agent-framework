# Home

<sub>Created: 2026-12-30 · Last updated: 2026-12-30</sub>

## 1. Microsoft Agent Framework の概要

[Microsoft Agent Framework](https://github.com/microsoft/agent-framework)（以下、MAF）は、Microsoft が開発し、MIT ライセンスのもとで公開しているオープンソースの開発フレームワークです。AI エージェントや複数のエージェントが連携するワークフローを構築するための機能を提供します。本サイトでは、Python SDK を使用して学習・検証します。

MAFは、AutoGen のシングル・マルチエージェント向けの設計と、Semantic Kernel の状態管理、拡張性、エンタープライズ向け機能などを発展させた後継のフレームワークです。

Microsoft Learnでは、両者との関係を次のように説明しています。

> In short, Agent Framework is the next generation of both Semantic Kernel and AutoGen.

出典：[Microsoft Learn — Microsoft Agent Framework](https://learn.microsoft.com/en-us/agent-framework/overview/)

MAFは、言語モデル（LLM）そのものではなく、AI モデルへの接続、Tool の実行、会話状態の管理、複数エージェントの連携など、AI エージェントをアプリケーションとして動作させるための機能を提供します。

厳密には、本書で使用する Azure OpenAI などのサービスでは、LLM（Large Language Model）そのものに直接アクセスするのではなく、API を通じてモデルを利用します。API の背後にある実行基盤には、状態管理や Tool 実行など、Harness に相当する機能が備わっている場合もあります。

そのため、本書ではモデルそのものを厳密に指す場合を除き、API を通じて利用するモデルを「AI モデル」と表記します。

参考：[Microsoft Learn — Use the Azure OpenAI Responses API](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses)

### 1-1. 主な機能領域

Microsoft Learnの Overview では、Agents、Harness Agent、Workflows、Integrations という 4 つの領域が紹介されています。

| 機能領域 | 概要 |
| --- | --- |
| Agents | AI モデルを利用して入力を処理し、必要に応じて Tool を呼び出して応答を生成する。 |
| Harness Agent | 計画、Todo 管理、コンテキスト圧縮、ファイル操作、Memory、承認などの機能を組み合わせ、複数ステップのタスクを進める。 |
| Workflows | Executor や Edge などを用いて、Agent や関数の処理順序、分岐、並列実行、結果の集約を制御する。 |
| Integrations | AI モデルプロバイダー、外部の Agent 実行基盤、MCP、Context Provider、Middleware などとの連携を提供する。 |

具体的な機能の有無や API は、使用する SDK のバージョンと Agent 実装によって異なります。

### 1-2. Agent、Harness、Workflow の関係

Agent、Harness、Agent Loop、Workflow は、それぞれ異なる役割を持ちます。

| 要素 | 役割 |
| --- | --- |
| Agent | AI モデル、指示、Tool などを組み合わせ、タスクに応じた判断と応答を行う。 |
| Harness | Agent の実行を支える仕組み。AI モデルや Tool の呼び出し、Session、Memory、計画、承認、Observability などを組み合わせる。 |
| Agent Loop | Agent の処理を繰り返す仕組み。MAF の Agent Loop 機能では、実行結果を評価し、完了条件を満たすまで Agent を再実行する。 |
| Workflow | Agent や関数を組み合わせ、処理順序、分岐、並列実行などの経路を明示的に制御する。 |

Microsoft Learnでは、MAF の Harness について次のように説明しています。

> The Harness composes existing Agent Framework building blocks rather than defining a separate agent runtime

出典：[Microsoft Learn — Agent Harness](https://learn.microsoft.com/en-us/agent-framework/concepts/harness)

つまり、MAF の Harness は独立した別の Agent 実行基盤ではなく、既存の Agent Framework の構成要素を組み合わせて実現する仕組みです。Agent Loop は Harness を構成し得る機能の一つであり、Harness そのものではありません。

```mermaid
flowchart TD
    U[User] --> A[Application]
    A --> W[Workflow]
    A --> G
    W --> E[Executor]
    E --> G
    E --> F[Function]

    subgraph H["Harness（Agent の実行構成）"]
        G[Agent] --> R["1 回の Agent 実行（AI モデル・Tool 呼び出しループ）"]
        R -.->|実行結果| L["Agent Loop（完了条件の評価・任意の機能）"]
        L -.->|未完了なら再実行| R
        C["Session / Context / Memory"] -.- R
        P["Plan / Todo / 承認 / Observability"] -.- R
    end

    R <-->|AI モデル呼び出し| M["AI モデル（API 経由）"]
    R <-->|Tool 呼び出し| T[Function Tool / MCP]
    T <--> S[External Systems]
```

Agentの反復処理には、次の 2 つのレベルがあります。

- **AI モデル・Tool 呼び出しループ（内側）**：1 回の Agent 実行の中で、AI モデルからの Tool 実行要求に応じて Tool を呼び出し、その結果を AI モデルに戻す処理を必要に応じて繰り返します。
- **Agent Loop（外側）**：MAF の `AgentLoopMiddleware` などを使用する場合、Agent の実行結果を評価して、必要に応じて Agent 自体を再実行します。完了条件や最大実行回数によって停止を制御します。

出典：[Microsoft Learn — Agent looping](https://learn.microsoft.com/en-us/agent-framework/agents/looping)

この図は各要素の責任分界を示す概念図であり、MAF のクラス構成やすべての実装に共通する実行順序を示したものではありません。図中の Agent Loop は任意の機能であり、すべての Harness で有効になるわけではありません。単一の Agent を Application から直接呼び出す構成も、Workflow によって複数の Agent や関数を連携させる構成も可能です。各実装における Harness の機能や責任分界は、第12章および第17章で扱います。

## 2. 本サイトについて

本サイトは、Microsoft Agent Framework の基本機能から、業務向け AI エージェントの設計・実装、異なる Agent Harness の統合までを体系的に学習した記録です。

リポジトリのサンプルコードの大半は生成 AI によって作成しています。コードを実際に実行し、AI モデルへの入力、Tool の実行、状態の変化、実行ログなどを観察することで、フレームワークの仕組みを理解することを目的としています。

単に正しい回答が生成されることだけではなく、次の点を重視します。

- Agent、AI モデル、Tool、Workflow、Application の役割と責任分界を理解する。
- 同一 Session と新規 Session、承認と拒否、成功と失敗など、異なる条件での動作を比較する。
- 認可、承認、状態の永続化、冪等性、Observability など、業務システムで必要になる設計を学習する。
- MAFの共通インターフェースを通じて、異なる Harness の実行方式と機能の適用範囲を比較する。

各学習ページでは、学習目的、基本概念、検証シナリオ、ソースコードのポイント、実測結果とその根拠を記述します。概念学習と実際にコードを実行して確認した結果は区別します。

サンプルは学習・検証を目的としたものであり、実運用にそのまま適用できることを保証するものではありません。

## 3. 学習環境

| 項目 | 内容 |
| --- | --- |
| 実装言語 | Python |
| Python 実行環境 | Python 3.14 |
| 仮想環境 | venv |
| パッケージ管理 | pip |
| フレームワーク | Microsoft Agent Framework Python SDK |
| 主な AI モデル接続 | Azure OpenAI v1 API（OpenAI SDK と OpenAIChatClient） |
| 外部 Harness | GitHub Copilot SDK、Claude Agent SDK |
| Claude の AI モデル接続 | Microsoft Foundry |
| API サーバー | FastAPI / Uvicorn |
| テレメトリー | OpenTelemetry |

### 3-1. AI モデル接続と Harness

| Agent 構成 | AI モデル接続 | 主な用途 |
| --- | --- | --- |
| Basic Agent（`Agent`） | Azure OpenAI / `gpt-6.1-sol` | Agent、Tool、Session、Workflow 等の基本機能 |
| MAF Harness Agent | Azure OpenAI / `gpt-6.1-sol` | Plan / Execute、Todo、Memory、Context Compaction |
| `GitHubCopilotAgent` | GitHub Copilot SDK / Azure OpenAI（BYOK） / `gpt-6.1-sol` | 外部 Harness との比較 |
| `ClaudeAgent` | Claude Agent SDK / Microsoft Foundry / `claude-sonnet-5` | 外部 Harness との比較・Workflow 連携 |

AI モデル名は学習で使用した指定値を示しています。AI モデルの提供状況やデプロイ名は利用する環境によって異なります。また、API キーなどの認証情報は環境変数で管理し、リポジトリには含めません。

## 4. 使用ライブラリとバージョン

動作結果の再現性を確保するため、**特に断りのない限り、本サイトの実装・検証は以下のパッケージバージョンを使用しています。**

### 4-1. Microsoft Agent Framework 関連

| パッケージ | バージョン | 主な用途 |
| --- | --- | --- |
| agent-framework-core | 1.26.0 | Agent、Session、Tool、Workflow、Middleware、Harness |
| agent-framework-openai | 1.18.2 | OpenAI / Azure OpenAI との AI モデル連携 |
| agent-framework-orchestrations | 1.4.2 | Multi-Agent Orchestration |
| agent-framework-github-copilot | 2.2.0 | GitHub Copilot SDK との統合 |
| agent-framework-claude | 1.0.0b261112 | Claude Agent SDK との統合 |

本リポジトリでは `agent-framework` メタパッケージはインストールせず、必要な個別パッケージを使用しています。

### 4-2. 主な関連ライブラリ

| パッケージ | バージョン | 主な用途 |
| --- | --- | --- |
| openai | 3.57.0 | OpenAI SDK |
| github-copilot-sdk | 1.0.16 | GitHub Copilot Harness |
| claude-agent-sdk | 0.2.140 | Claude Agent SDK |
| mcp | 2.3.0 | MCP Client / Server |
| pydantic | 2.14.4 | 構造化出力、データモデル、入力検証 |
| fastapi | 0.170.1 | Agent の API 公開 |
| uvicorn | 0.55.0 | ASGI サーバー |
| httpx | 0.29.0 | HTTP クライアント |
| opentelemetry-api | 1.45.2 | OpenTelemetry API |
| opentelemetry-sdk | 1.45.2 | OpenTelemetry SDK |
| python-dotenv | 1.2.4 | 環境変数の読み込み |

全パッケージの一覧は [requirements.txt](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/requirements.txt) を参照してください。

この一覧は学習で使用した検証環境を示すもので、最新版や本番環境向けの推奨バージョンを示すものではありません。異なるバージョンでの検証は該当するページに個別に記載します。公式資料で紹介されている新しい機能についても、この固定バージョンで実際に利用・検証した機能とは区別します。

## 5. 学習内容

| 章 | 主な学習内容 | 実験番号 |
| --- | --- | --- |
| 第01章 概念とアーキテクチャ | Agent、Workflow、Harness の基本概念と責任分界 | 概念学習 |
| 第02章 最初の Agent と開発環境 | Agent の作成、Streaming、Chat Client | 01〜03 |
| 第03章 Tools / Function Calling | Function Tool の定義・要求・実行・結果の処理 | 04 |
| 第04章 Session / Conversations | 会話状態、Session の分離、保存・復元 | 05〜06 |
| 第05章 Memory / RAG | Context Provider、Memory、File Memory、外部知識検索 | 07〜11 |
| 第06章 MCP Integration | MCP Client、Tool Discovery、Stdio、Tool の比較 | 12〜15 |
| 第07章 Middleware | 実行順序、並行処理、例外処理 | 16〜19 |
| 第08章 Security / Approval | Tool 承認、認可、Fail Closed、MCP・サプライチェーンセキュリティ | 20〜24 |
| 第09章 Workflow | Executor、Edge、条件分岐、Fan-out / Fan-in | 25〜28 |
| 第10章 Multi-Agent | Sequential、Concurrent、Handoff、Group Chat | 29〜32 |
| 第11章 Human-in-the-Loop | 人による判断、承認、Checkpoint と再開 | 33〜36 |
| 第12章 Agent Harness | Magentic、実行制限、Agent Loop、Middleware、Retry、Caching | 37〜44 |
| 第13章 Skills / Sandbox | Agent Skills、File Access、Shell Tool、実行環境の隔離 | 45〜47 |
| 第14章 Hosting / Deployment | Agent の API 公開、Session 管理・永続化、Foundry Hosted Agents | 48〜49 |
| 第15章 Observability / Governance | Streaming Events、OpenTelemetry、監査、Microsoft Agent 365 | 50〜52 |
| 第16章 Integrated Agent | 問い合わせ分類、検索、回答生成・評価、承認、認可、API、テスト | 53〜56 |
| 第17章 Harness Abstraction / Integration | Basic Agent・MAF Harness・Copilot・Claude の比較と異種 Harness の統合 | 57〜61 |

## 6. ソースコードと実行結果

| 項目 | 参照先 |
| --- | --- |
| GitHub リポジトリ | [learning-microsoft-agent-framework](https://github.com/piyo123/learning-microsoft-agent-framework) |
| サンプルコード | [src/](https://github.com/piyo123/learning-microsoft-agent-framework/tree/main/src) |
| 実行結果 | [src/results.md](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/src/results.md) |
| 依存パッケージ | [requirements.txt](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/requirements.txt) |

各個別ページでは、ソースコード全体へのリンクと重要箇所の説明を示し、実行結果は記録されたログの該当行へのリンクで参照できるようにします。実測時点のコードやログを引用する際は、コミット SHA により参照するバージョンを固定します。

## 参考 URL

- [Microsoft Learn — Microsoft Agent Framework](https://learn.microsoft.com/en-us/agent-framework/overview/)
- [Microsoft Agent Framework — GitHub](https://github.com/microsoft/agent-framework)
- [Microsoft Agent Framework — LICENSE（MIT License）](https://github.com/microsoft/agent-framework/blob/main/LICENSE)
- [Microsoft Learn — Agent Harness](https://learn.microsoft.com/en-us/agent-framework/concepts/harness)
- [Microsoft Learn — Agent looping](https://learn.microsoft.com/en-us/agent-framework/agents/looping)
- [Microsoft Learn — Microsoft Foundry](https://learn.microsoft.com/en-us/azure/foundry/)
- [Microsoft Learn — Use the Azure OpenAI Responses API](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses)
- [GitHub Docs — Copilot SDK / Microsoft Agent Framework integration](https://docs.github.com/en/copilot/how-tos/copilot-sdk/integrations/microsoft-agent-framework)
- [Claude Agent SDK — Overview](https://code.claude.com/docs/en/agent-sdk/overview)
- [Model Context Protocol](https://modelcontextprotocol.io/)
- [OpenTelemetry](https://opentelemetry.io/)
