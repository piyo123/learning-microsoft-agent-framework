# 52-2. Microsoft Agent 365 / Governance (概念学習のみ)

## 1. 学習目的

Microsoft Agent Framework（MAF）によって開発されたAIエージェントを、
組織全体で管理・統制するためのMicrosoft Agent 365の位置づけを理解する。

- Microsoft Agent 365とMAFの責任分界
- Agent IdentityとAgent Registryの関係
- Microsoft Entra、Purview、Defenderとの関係
- OpenTelemetryによるObservabilityとの統合
- AIエージェントの開発・実行基盤とControl Planeの違い

本内容は2026年12月30日時点の公式情報に基づく。

## 2. Microsoft Agent 365とは

Microsoft Agent 365は、組織内のAIエージェントを発見、管理、
統制、保護するためのControl Plane（管理・制御基盤）である。

Microsoft製のエージェントだけでなく、
サードパーティーのエージェントも管理対象にできる。

Microsoftの公式サービス説明では、以下のように定義されている。

> Microsoft Agent 365 is a Microsoft 365 service that provides a centralized control plane for AI agents.

### 主要な4つの柱

| 項目 | 説明 |
|---|---|
| Management | Agent Registry、所有者、利用状況、公開状態などの管理 |
| Governance | ポリシー、承認、アクセス制御、ライフサイクル管理 |
| Security | 認証・認可、脅威検出、データ保護 |
| Business Value | 利用状況、コスト、導入効果の把握 |

### 概念構成

    Microsoft Agent 365（Control Plane）
    |
    +-- Management
    +-- Governance
    +-- Security
    +-- Business Value
    |
    +-- Microsoft Agent Frameworkで開発されたAgent
    +-- Copilot Studioで開発されたAgent
    +-- Microsoft Copilot Harnessを使用するAgent
    +-- サードパーティーAgent

利用可能な統合方式や管理機能は、各Agentの実装や実行基盤によって異なる。

## 3. Microsoft Agent Frameworkとの違い

| 比較項目 | Microsoft Agent Framework | Microsoft Agent 365 |
|---|---|---|
| 位置づけ | 開発フレームワーク | Control Plane |
| 管理対象 | 個々のAgentやWorkflow | 組織全体のAIエージェント |
| Agent Loop | 実行・制御する | 原則として担当しない |
| Model Invocation | 実行する | 原則として担当しない |
| Tool Invocation | 実行・制御する | 管理・統制・監視を支援する |
| Session State | 管理する | Agentの実行時状態を管理する基盤ではない |
| Observability | テレメトリーを生成する | 組織レベルの可視化・監査に活用する |
| Governance | 開発者が実行制御を実装する | 組織全体のガバナンスを支援する |

Microsoft Agent 365 SDKは、MAFなどの開発フレームワークを
置き換えるものではなく、既存のAgentを拡張するものである。

公式ドキュメントでは、Agent 365 SDKについて以下のように説明されている。

> It doesn't build, host, deploy, orchestrate, or execute the agent.

Agent 365 SDKは、Agent自体の開発、ホスティング、
オーケストレーション、実行を担うものではない。

## 4. Microsoft Agent 365を構成する主要サービス

| サービス | 主な役割 |
|---|---|
| Microsoft 365 Admin Center | Agent Registry、所有者、公開・利用状況の管理 |
| Microsoft Entra Agent ID | AgentのID、認証、認可、条件付きアクセス |
| Microsoft Purview | データ保護、コンプライアンス、監査 |
| Microsoft Defender | 脅威の検出、調査、セキュリティ対策 |
| Microsoft OpenTelemetry | テレメトリーの収集・送信 |
| Microsoft Agent 365 SDK | Agent Identity、統制されたToolアクセス、通知の統合 |
| Work IQ MCP Servers | 管理されたMicrosoft 365リソースへのアクセス |

Microsoft Agent 365は、これらのサービスを組み合わせて
組織全体のAIエージェントの管理・統制を支援する。

## 5. Microsoft Entra Agent IDとの関係

### Identity Object

| Identity Object | 役割 |
|---|---|
| Agent Identity Blueprint | Agentの認証設定や共通権限などを定義するテンプレート |
| Agent Identity | 個々のAgentが使用するMicrosoft Entra上のID |
| Agent User Account | メールボックスなどのユーザーリソースが必要な場合に使用する追加アカウント |
| Sponsor | Agentの目的やライフサイクルに責任を持つ人またはグループ |

Multi-instance Blueprintを利用する場合、
一つのBlueprintから複数のAgent Identityを生成できる。

    Agent Identity Blueprint
    |
    +-- Agent Identity A
    +-- Agent Identity B
    +-- Agent Identity C

共通権限をBlueprintで定義し、個別の権限をAgent Identityに
設定することが可能である。

ただし、権限の宣言と管理者による権限付与・同意は別の処理である。

### Agent RegistryとAgent IDの違い

| 機能 | 管理主体 |
|---|---|
| 組織内のAgentの一覧・発見・管理 | Microsoft Agent 365 |
| Agentの認証・認可・ID管理 | Microsoft Entra Agent ID |

Microsoftの方針では、Agent RegistryをAgent 365に統合し、
Microsoft EntraはIDとアクセス制御の基盤を担当する。

## 6. Microsoft Agent 365とOpenTelemetryの関係

MAFが生成したテレメトリーをOpenTelemetryを通じて送信することで、
Agent 365による可視化、セキュリティ監視、監査に活用できる。

### 概念構成

    Microsoft Agent Framework
    |
    +-- Agent Loop
    +-- Model Invocation
    +-- Tool Invocation
    +-- Workflow
    |
    v
    OpenTelemetry Instrumentation
    （Trace・Span・Attributesの生成）
    |
    v
    Microsoft OpenTelemetry Distro
    （収集・属性付加・認証付き送信）
    |
    v
    Agent 365 Observability
    |
    +-- Microsoft 365 Admin Center：活動状況
    +-- Microsoft Defender：脅威検出・調査
    +-- Microsoft Purview：監査

### テレメトリーの統合方式

| 方式 | 位置づけ |
|---|---|
| Microsoft OpenTelemetry Distro | 新規統合で推奨される方式 |
| Agent 365 Observability SDK | 従来の方式・非推奨 |
| Direct OpenTelemetry | 既存のOTelパイプラインなどを利用する直接統合方式 |

Microsoft Agent 365 SDK 3.0では、従来のAgent 365 Observability SDKに
代わり、Microsoft OpenTelemetry Distroの利用が推奨されている。

Microsoft OpenTelemetry Distroは、Agent 365だけでなく、
Azure MonitorやOTLP対応バックエンドへの送信もサポートする。

ただし、任意の独自Metricsや監査ログが無条件にAgent 365へ
取り込まれるわけではない。

対応するデータモデル、必須属性、認証要件に従う必要がある。

## 7. MAF標準SpanとAgent 365の対応

| MAFで観察したSpan | Agent 365での操作 | 意味 |
|---|---|---|
| `invoke_agent PriceAgent` | `invoke_agent` | Agent実行 |
| `chat gpt-6.1-sol` | `chat` | モデル呼び出し |
| `execute_tool get_price` | `execute_tool` | Tool実行 |

これらの対応イベントは、必要な設定を満たすことで、
Microsoft DefenderやMicrosoft Purviewで確認できる。

### Microsoft Purviewの監査レコード

| Record Type | 内容 |
|---|---|
| `AIInvokeAgent` | Agent実行 |
| `AIInferenceCall` | モデル呼び出し |
| `AIExecuteTool` | Tool実行 |

### Microsoft DefenderのAdvanced Hunting

Agent 365のテレメトリーをCloudAppEventsテーブルから
検索・分析できる。

| ActionType | 内容 |
|---|---|
| `InvokeAgent` | Agent実行 |
| `InferenceCall` | モデル呼び出し |
| `ExecuteToolBySDK` | Tool実行 |

Microsoft Purviewでの監査やMicrosoft Defenderでの調査には、
各サービスのライセンス、接続、監査収集などの設定が必要となる。

## 8. Agent 365におけるIDとテレメトリー

| ID | 役割 |
|---|---|
| MAF Agent ID | フレームワーク内でのAgentの識別 |
| Session ID | 会話やAgentの状態の識別 |
| Trace ID | 一連の処理の識別 |
| Span ID | 個別の処理の識別 |
| Microsoft Entra Agent Identity | 認証・認可に使用するAgentのID |

MAF内部のAgent IDとMicrosoft Entra Agent Identityは
必ずしも同じものではない。

Agent 365のテレメトリー送信では、
`gen_ai.agent.id` に設定されたIDと認証されたAgentの
アプリケーションIDの整合性が検証される。

これにより、単なる識別子ではなく、認証されたAgent Identityと
テレメトリーを関連付ける仕組みが提供される。

## 9. これまでの学習内容との対応

| 学習内容 | Agent 365との関係 |
|---|---|
| Session管理 | Agent実行時の状態管理。引き続き実行基盤が担当 |
| Workflow | 業務プロセスのオーケストレーション |
| Human-in-the-loop | 個々の業務操作に対する人の承認 |
| Authorization Middleware | アプリケーション固有の業務認可 |
| Tool Approval Middleware | 個々のTool実行の承認 |
| Execution Limits | Agentの実行制御 |
| OpenTelemetry Trace | Agentの実行経路の可視化・監査への活用 |
| OpenTelemetry Metrics | 性能・利用量などの定量的な監視 |
| Telemetry Security | 収集する機微情報の制御 |
| Audit Log | 実行主体・業務操作・結果の記録 |
| Microsoft Agent 365 | 組織レベルの管理・セキュリティ・ガバナンス |

Agent 365を導入しても、アプリケーション固有の実行制御や
業務認可の実装が不要になるわけではない。

## 10. 責任分界

| レイヤー | 主な担当 |
|---|---|
| LLM | 推論、文章生成、Tool Callの判断 |
| Agent Framework / Harness | Agent Loop、Tool実行、Context管理 |
| Application | 業務ロジック、業務認可、承認、独自監査 |
| Hosting Platform | Agentの実行環境、可用性、スケーリング |
| OpenTelemetry | テレメトリーの生成・収集・伝播・送信 |
| Microsoft Entra | Identity、認証、認可 |
| Microsoft Agent 365 | 組織全体のAgent管理・統制 |
| Microsoft Defender / Purview | セキュリティ監視、データ保護、コンプライアンス、監査 |

これらは競合する機能ではなく、異なるレイヤーの責任を担う。

## 11. 公式サンプル

Microsoftは、Microsoft Agent FrameworkとMicrosoft Agent 365を
組み合わせたPythonの公式サンプルを提供している。

2026年12月9日公開のサンプルでは、以下の内容が扱われている。

- Microsoft OpenTelemetry DistroによるObservability
- Microsoft Agent 365 SDKによる通知
- MCP Tools
- Microsoft 365 Agents SDKによるホスティング

本学習では概念学習にとどめ、
追加SDKの導入や実テナントへの登録・送信は行わない。

実機での統合やSDKのバージョン互換性については未検証であり、
実装時には公式ドキュメントと依存パッケージを確認する必要がある。

## 12. 学習結果

- Microsoft Agent 365はAIエージェントの開発フレームワークではなく、
  組織全体のControl Planeである。
- MAFが担当するAgentの実行制御と、Agent 365が担当する
  組織全体のガバナンスは異なるレイヤーに位置する。
- Microsoft Entra Agent IDによって、AgentのIDとアクセス権限を管理する。
- OpenTelemetryによって、Agentの実行情報を組織の監視・監査基盤へ
  連携できる。
- Microsoft DefenderとMicrosoft Purviewによって、
  セキュリティ調査や監査を支援できる。
- 組織レベルのガバナンスと、アプリケーション固有の業務制御を
  組み合わせることが重要である。

## 13. 参考情報

### Microsoft Agent 365

- [Microsoft Agent 365 – Overview](https://learn.microsoft.com/en-us/microsoft-agent-365/overview)
- [Microsoft Agent 365 – Service Description](https://learn.microsoft.com/en-us/office365/servicedescriptions/microsoft-agent-365/microsoft-agent-365)
- [Microsoft Agent 365 SDK overview](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/agent-365-sdk)

### Agent Identity

- [Agent 365 Identity](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/identity)
- [Agent Identity Blueprints](https://learn.microsoft.com/en-us/entra/agent-id/agent-blueprint)
- [Agent Registry convergence with Microsoft Agent 365](https://learn.microsoft.com/en-us/entra/agent-id/agent-registry-convergence)

### Observability

- [Microsoft OpenTelemetry Distro](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/microsoft-opentelemetry)
- [Agent 365 Observability Data Model and Concepts](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/observability-concepts)
- [Agent 365 Observability Attribute Reference](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/observability-attribute-reference)

### 公式サンプル

- [Agent Framework Sample Agent – Python](https://learn.microsoft.com/en-us/samples/microsoft/agent365-samples/agent-framework-sample-agent---python/)
- [Quickstart: Set up and run the Python Agent Framework sample agent](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/quickstart-python-agent-framework)