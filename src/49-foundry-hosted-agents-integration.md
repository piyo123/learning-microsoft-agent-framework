# Foundry Hosted Agents Integration (概念学習のみ)

## 1. 学習目的

Microsoft Agent Framework（MAF）で実装したAgentやWorkflowを、Microsoft Foundryのマネージド実行基盤で提供するアーキテクチャを理解する。
本資料に記載するHosting機能は2026-12-29時点で確認した公式資料に基づく概念であり、固定バージョンでの動作を保証するものではない。

- Self-hostingとFoundry Hosted Agentsの違い
- MAF Hosting Integrationの役割
- Hosting方式と通信プロトコルを独立して選択する考え方
- AgentSession、Conversation、Session、業務状態の違い
- Agent Identity、ユーザーの委任権限、Tool実行時の認可
- 実行ライフサイクル、状態復元、長時間実行の責任分界点

## 2. MAFとFoundry Hosted Agentsの位置づけ

MAFはAgentとWorkflowを構築・実行するためのフレームワークである。一方、Foundry Hosted Agentsは、独自に構築したAgentアプリケーションをMicrosoftの管理する基盤で稼働させるHosting方式である。

Foundryを利用する場合でも、Agent Loop、Toolの業務ロジック、Instructions、Workflowなどは、利用するフレームワークや開発したコードによって決まる。

公式ドキュメントは次のように説明している。

> This is an operational choice between Microsoft-managed Foundry Hosted Agents and self-hosting; it is separate from the protocol that clients use to reach your agent.

出典：[Microsoft Learn - Hosting Agent Framework applications][1]

つまり、Hostingを選ぶことと、Agentにアクセスするプロトコルを選ぶことは、別の設計判断である。

### 2-1. Self-hosting（48シリーズ）

```mermaid
flowchart TB
    C[Client] -->|HTTP /agent/run| API
    subgraph Self[Self-hosted application]
        API[自作FastAPI endpoint]
        R[認証・認可 / Session管理 / 実行制御]
        A[MAF Agent / Workflow]
        API --> R --> A
        R <--> S[(Session store)]
        A --> T[Function Tools / MCP]
    end
    A <-->|Model API| L[LLM]
```

48-2、48-3では、自作HTTP API、ユーザーごとのSession管理、会話状態の永続化、排他制御などをアプリケーション側に実装した。

### 2-2. Foundry Hosted Agents

```mermaid
flowchart TB
    C[Client] --> E[Foundry protocol endpoint]
    subgraph F[Microsoft Foundry Agent Service]
        E --> R[Identity / routing / session lifecycle]
        R --> H
        subgraph Runtime[Hosted agent runtime]
            H[MAF Hosting Integration]
            A[MAF Agent / Workflow]
            H --> A
            A --> T[Function Tools / MCP]
        end
        R <--> S[(Managed state services)]
        H <--> S
    end
    A <-->|Model API| L[LLM]
```

この図は論理的な責任分界を表したものであり、内部ネットワークやストレージの物理配置を示すものではない。

Hosting IntegrationはAgentを外部プロトコルへ接続するためのアダプターである。モデル呼び出しのChat Clientや、Agent Loopそのものを置き換える部品とは異なる。

## 3. Hosting Integrationの役割

48-2ではFastAPIのハンドラーから直接 `agent.run()` を呼び出した。Hosting Integrationを使用する構成では、Hostがプロトコルのリクエストを解釈し、AgentまたはWorkflowの実行と応答の変換を仲介する。

現在の公式ドキュメントでは、Python向けに以下の統合パッケージが案内されている。[2]

| プロトコル | パッケージ | 主なHostクラス | 公式資料上の状態 |
|---|---|---|---|
| Responses | `agent-framework-foundry-hosting-responses` | `ResponsesHostServer` | Release Candidate |
| Invocations | `agent-framework-foundry-hosting-invocations` | `InvocationsHostServer` | Release Candidate |
| A2A | `agent-framework-foundry-hosting-a2a` | `A2AHostServer` | Experimental |

それぞれに対応するWorkflow向けのHostも用意されている。共通のHostingパッケージは、状態保存、リクエストスコープ、OAuth同意の処理などを支える。

マネージドサービスとしてのFoundry Hosted Agentsは一般提供（GA）である一方、個々のPython統合パッケージの成熟度は異なる。最新資料に登場する新しいHostクラスを、固定バージョンの学習環境で利用できるとは限らない。

**利用するAgent Framework、Hosting Integration、Hosting基盤は別々のレイヤーであり、各レイヤーのバージョンと互換性を確認して組み合わせる必要がある。**

## 4. プロトコルの選択

| プロトコル | 主な用途 | 開発者が考慮すること |
|---|---|---|
| Responses | 会話型Agent、Toolを利用するアシスタント | OpenAI互換の入出力、会話の継続、保存ポリシー |
| Invocations | 独自JSONの業務API、Webhook | スキーマ、処理結果、独自ストリーミングや状態管理 |
| Invocations (WebSocket) | 双方向通信が必要な音声など | 接続中の入出力と切断への対応 |
| Activity | Microsoft 365のチャネル連携 | チャネル固有のイベントやメッセージ |
| A2A passthrough（Preview） | Agent間の通信 | Agent Card、Task、contextIdなどA2A固有の契約 |

参考：[Hosted agents in Foundry Agent Service][3]

Responsesを選択した場合、外部クライアントはOpenAI互換APIを通じてMAFで構築したAgentを利用できる。クライアントがMAFを直接利用する必要はない。

### 4-1. 外側のResponses APIと内側のモデルAPI

```mermaid
flowchart LR
    C[Client SDK] -->|Outer Responses API| H[Hosting Integration]
    H --> A[MAF Agent Loop]
    A <-->|Inner model API| L[Model service]
    A --> T[Application tools]
```

外側のResponses APIはAgentの呼び出しを表す。内側のモデルAPIはAgentがLLMを利用するための通信であり、1回のAgent呼び出しで複数回のモデル呼び出しが発生し得る。

これは39-1で確認したAgent RunとModel Requestの違いと同じである。外側と内側のレスポンスIDを混同しないことが重要になる。

## 5. 状態管理の責任分界点

### 5-1. SessionとConversationを区別する

| 概念 | 意味 |
|---|---|
| MAF AgentSession | Agent Run間で必要な状態を保持するフレームワーク上のオブジェクト |
| Foundry Conversation | 会話メッセージなどを結び付けるサービス上の論理的な履歴 |
| Foundry Session | 論理的な実行・隔離の単位。対応する実行資源を必要時に利用する |
| Response ID | Responsesプロトコルの特定の応答を識別するID |
| Durable State Store | アプリケーションやフレームワークが任意の状態を永続化するためのストア |
| Workflow Checkpoint | Workflow実行を再開するための状態のスナップショット |

これらの識別子は異なるレイヤーのものであり、同じ値であることを前提としない。

48-3-2では `AgentSession.to_dict()` と `AgentSession.from_dict()` を利用してアプリケーション自身がJSONファイルを管理した。Foundryを利用する場合も、どの状態を保存するか、その状態が誰に属するかを把握する必要がある。

### 5-2. ResponsesとInvocationsの履歴管理

Responsesでは、プロトコル側の会話継続機能を利用できる。Invocationsでは、一般的な業務リクエストを扱うため、プラットフォームがResponsesと同じように会話履歴を構築するとは限らない。

MAFのInvocations Hosting Integrationは、構成された保存先からAgentSessionを復元する機能を提供する。この機能とFoundry側のプロトコルによる履歴管理は区別して理解する。[2][3]

### 5-3. history_sourceと保存の主体

現在のResponses Hosting Integrationでは、モデルに渡す履歴の管理主体を `history_source` で選ぶ設計が説明されている。[2]

| history_source | モデルに渡す会話履歴の管理主体 |
|---|---|
| `host_managed`（既定） | Hostが保存された外側の会話記録を組み立て直す |
| `inference_service` | 推論サービスが履歴を管理し、Hostが継続に必要なIDを保持する |
| `agent_managed` | AgentのHistoryProviderが履歴を管理する |

37シリーズで、推論サービス側の履歴管理とアプリケーション側の履歴管理が不整合になる問題を学習した。Hosting環境でも複数の履歴管理主体が重複して履歴を追加しないように設計する必要がある。

特に、以下の2種類の `store` は異なるレイヤーに属する。

| 設定 | 役割 |
|---|---|
| 外側のResponsesリクエストの `store` | Host側の応答・Session状態などの保存を制御する |
| AgentのChat Clientに渡す内側の `store` | 下流モデルサービスにおける保存を制御する |

現在のHostでは、外側のリクエストを `store=false` とした場合、継続に必要なHost管理状態は保存しない。過去の学習で使用したAgent側の `default_options={"store": False}` と同じ意味だと考えてはならない。

これらのHost固有の設定は、最新公式ドキュメント上の機能であり、固定SDKで実行して確認したものではない。

## 6. Agent Identityとユーザー権限

Hosting側でIDが用意されることと、業務システムへのアクセスが認可されることは別の問題である。

| ID | 用途 |
|---|---|
| 呼び出し元ユーザーまたはサービスのID | Agentの利用権限や委任元の識別 |
| Agent Identity | Agentが実行時に認証し、許可されたモデルやToolなどへアクセスする主体 |
| Foundry ProjectのManaged Identity | イメージ取得など、プロジェクト側の基盤操作に使用するID |

FoundryではデプロイしたAgentに専用のEntra IDベースのIDが割り当てられる。一方、外部の業務リソースへのアクセスには適切な権限付与が必要である。[3]

```mermaid
flowchart LR
    U[User identity] -->|Invoke authorized agent| E[Foundry endpoint]
    E --> A[Agent with agent identity]
    A -->|Agent permissions| B[Downstream service]
    A -.->|Supported delegated flow in user context| D[User-authorized service]
```

Microsoft 365などの対応する対話型連携では、ユーザーの委任権限を用いるOAuth 2.0 On-Behalf-Of（OBO）フローを利用できる場合がある。ユーザーがいないバックグラウンド実行では、Agent自身の権限を使用する方式がある。

ただし、呼び出し元のBearer TokenがそのままAgentコードに渡されるという前提は置かない。対応する連携、同意、テナントポリシー、個別のToolやリソース側の認可要件を確認する。

48-3-1で学んだSessionの所有者確認、40-2で学んだFunction Middlewareによる認可、43-2で学んだHuman-in-the-loopによる承認には、それぞれ別の目的がある。

| 制御 | 目的 |
|---|---|
| 認証 | 誰が呼び出しているかを確認 |
| Session認可 | どの会話状態にアクセスできるかを判断 |
| リソース認可 | どの業務データや操作を利用できるかを判断 |
| Tool実行時のポリシー | Toolの種類や引数に基づき実行を制御 |
| Human-in-the-loop | 必要な操作に対し人間の判断を要求 |

Hosting側のセキュリティ機能を利用しても、業務固有の認可や承認のルールをAgentの指示だけに委ねてよいわけではない。

## 7. Lifecycle Management

### 7-1. 論理Sessionと実行プロセス

通常のVolume-backed Sessionでは、論理的なSessionを維持しながら、アイドル時に実行資源を解放し、必要時に再確保するという動作が可能である。[3]

```mermaid
flowchart LR
    A[Initial request] --> B[Active compute]
    B -->|Idle timeout| C[Compute released]
    C -->|Resume same session| D[State restored / new compute]
    D -->|Requests| B
```

通常のSession用ファイルシステムと、起動済み状態のBaselineを再利用するMemory Snapshotは同じ仕組みではない。Snapshot方式には、アイドル後の復元時にローカルファイルやプロセスメモリを引き継がないという制約がある。[4]

したがって、Agentの全状態が無条件に保持されると解釈してはいけない。

### 7-2. Durable State Store

公式ドキュメントには、次の記述がある。

> Unlike sessions and conversations, the platform doesn't populate the store automatically.

出典：[Durable state store for Microsoft Foundry hosted agents][5]

ストアはアプリケーション独自の状態を永続化する手段であり、Agentコードまたは対応するフレームワーク統合が必要な保存・読み込みを行う。

利用例は、Workflow Checkpoint、業務処理の進捗、Agent固有の設定、ユーザーの設定などである。保存キー、ユーザー分離、保持期間、競合制御などを設計する必要がある。

### 7-3. 長時間実行と障害復旧

以下は異なる問題である。

| 機能 | 解決する問題 |
|---|---|
| Session persistence | 後続の対話で会話状態を利用する |
| Background execution | HTTPの最初の応答後も処理を継続する |
| Resilient execution | プロセスの中断後に処理を安全に再開する |
| Workflow Checkpoint | Workflowを保存した実行段階から復元する |

Foundryの長時間実行に関する公式説明では、責務を次のように分けている。

> The runtime preserves execution metadata. Your application preserves domain progress.

出典：[Resilience for long-running Microsoft Foundry hosted agents][6]

例えば、購入・発注を行うAgentが障害から再開する際、Hosting基盤が処理を再実行できても、二重発注を防ぐ責任はアプリケーションに残る。実行済み操作の記録、冪等性キー、業務状態のチェックポイント等が必要になる。

35で学習したWorkflow Checkpointと、48-3-2で学習したAgentSessionの保存は目的が異なる。この区別はFoundry上でも変わらない。

## 8. これまでの実装との責任分界点の比較

| 機能 | Self-hosting（48シリーズ） | Foundry Hosted Agents + MAF |
|---|---|---|
| Agent Loop、Instructions、Tools | MAF / 自作コード | MAF / 自作コード |
| Workflowの業務ロジック | MAF / 自作コード | MAF / 自作コード |
| APIの受付・プロトコル変換 | 自作API | Hosting Integration / Foundry |
| 呼び出し元の認証・検証 | 自作API / 認証基盤 | Foundryの機能 / アプリケーション |
| Sessionのユーザー分離 | 自作Session管理 | Foundry / Hosting Integrationの対応機能と追加の業務認可 |
| モデル履歴の管理 | MAF・推論サービスの選択 | Host・MAF・推論サービスの選択 |
| Session・アプリ状態の保存 | 自作ストア | Hosting Integration / Foundry state services / 自作ストア |
| Toolの実行可否・業務承認 | 自作Middleware / HITL | 自作Middleware / HITL / 対応する基盤機能 |
| 実行資源の配置・停止・再開 | Hosting基盤と運用設計 | Foundryのマネージド機能 |
| 障害時の業務状態の安全な復旧 | アプリケーション / Workflow | Foundryの復旧機能 + アプリケーション |
| Observability | 自作ログ / OpenTelemetry | 基盤の監視機能 + MAF / アプリの計測 |

Foreground/Background、Sessionの保持方式、履歴管理などは、選んだプロトコル・統合パッケージ・設定によって変わる。表は固定された責任の一覧ではなく、設計時に確認するレイヤーの整理である。

## 9. 他のHarnessとの関係

Foundry Hosted Agentsは、MAFだけを実行するための基盤ではない。公式資料ではMicrosoft Copilot SDK、Claude Agent SDK、OpenAI Agents SDKなどを用いる構成についても案内されている。[3]

これは、Hostingの仕組みと内部のAgent実行方式を分離できることを示す。

```text
Client / Application
        |
Protocol and Hosting Layer
        |
Agent implementation / Harness
        |
LLM, Tools, State, Memory
```

ただし、異なるHarnessが同じHosting基盤で稼働できることと、ハーネス間のSessionや実行状態をそのまま交換できることは異なる。共通の呼び出し契約と、固有の状態モデル・機能の差異を確認する必要がある。

## 10. まとめ

1. Hosting基盤はAgentを稼働させる仕組みであり、Agent Loopそのものではない。
2. Hosting IntegrationはMAFと外部の通信・Hosting契約を接続する役割を持つ。
3. Hosting方式の選択と、Responses・Invocations等のプロトコルの選択は独立している。
4. AgentSession、Conversation、Session、Checkpointは異なる層の状態である。
5. マネージドHostingは多くの運用処理を引き受けるが、業務固有の認可、状態管理、冪等性、監査の責任がなくなるわけではない。


## 公式参考情報

[1]: https://learn.microsoft.com/en-us/agent-framework/hosting/
[2]: https://learn.microsoft.com/en-us/agent-framework/hosting/foundry-hosted-agent
[3]: https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/hosted-agents
[4]: https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/use-hosted-agent-memory-snapshots
[5]: https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/agent-state-store
[6]: https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/long-running-agent-resilience

- [Hosting Agent Framework applications][1]
- [Foundry Hosted Agents — Agent Framework integration][2]
- [Hosted agents in Foundry Agent Service][3]
- [Enable memory snapshots for hosted agents][4]
- [Durable state store for Microsoft Foundry hosted agents][5]
- [Resilience for long-running Microsoft Foundry hosted agents][6]
- [Host Microsoft Agent Framework agents as Foundry hosted agents](https://learn.microsoft.com/en-us/azure/foundry/how-to/develop/framework-hosted-agents)

公式情報確認日：2026-12-29。機能の提供状態、SDK/API名、対応プロトコルは将来変更される可能性がある。
