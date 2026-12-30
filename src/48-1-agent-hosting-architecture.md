# Agent Hosting Architecture (概念学習のみ)

## 1. 学習目的

これまでは、Microsoft Agent Framework（MAF）でAgentを構築し、ローカルのPythonアプリケーションとして実行してきた。ここからは、構築したAgentを継続的に稼働させ、外部のアプリケーションや利用者にサービスとして提供するための設計を学習する。

- Agent FrameworkとHosting基盤の違いを理解する。
- Self-hostedとManaged Hostingの責任分界点を整理する。
- Agentの実行環境、LLMの実行環境、Sandboxの違いを理解する。
- Hosting方式と通信プロトコルを独立して選択する考え方を学ぶ。
- Microsoft Foundry Hosted Agentsの位置づけを理解する。
- サービスとしてAgentを提供する際の設計課題を整理する。

### 学習環境と検証範囲

| 項目 | 内容 |
|---|---|
| MAF Core | `agent-framework-core==1.26.0` |
| OpenAI Integration | `agent-framework-openai==1.18.2` |
| LLM接続 | Azure OpenAI v1 API / `AsyncOpenAI` / `OpenAIChatClient` |
| 48-1 | 概念学習。追加パッケージの導入、クラウドリソースの作成、デプロイは行わない |
| 後続のハンズオン | 固定バージョンを維持し、利用できない機能は概念学習とする |

## 2. これまでのアーキテクチャ

これまでは、PowerShellからPythonプログラムを起動し、アプリケーション自身がAgentの生成・実行・終了を制御してきた。

```mermaid
flowchart TD
    P[PowerShell: python sample.py] --> A
    subgraph Local[Local Python Application]
        A[Application Logic: main / agent.run] <--> M[Microsoft Agent Framework]
        M --- T[Tools / Session / Middleware / Agent Loop]
    end
    M <-->|Responses API| L[Azure OpenAI / Model Inference]
```

この構成でもAgentの業務ロジックは実行できるが、外部の利用者やアプリケーションから継続的に利用するサービスとして提供するには、HTTPリクエストの受信、認証・認可、セッション管理、デプロイ、スケーリングなどを考慮する必要がある。

## 3. Agent Hostingとは何か

Agent Hostingとは、Agentを外部から利用できるように配置し、その実行環境を運用することである。Agentを構築するフレームワークと、そのAgentを稼働させるHosting基盤は異なるレイヤーである。

| レイヤー | 主な役割 | 代表例 |
|---|---|---|
| Client | Agentの利用 | Webアプリ、Teams、他のAgent |
| API / Protocol | クライアントとの通信 | REST、Responses API、A2A、AG-UI |
| Hosting | サービスの稼働・実行環境の管理 | Azure Container Apps、Foundry Hosted Agents |
| Agent Framework | Agentの構築、拡張、統合 | Microsoft Agent Framework |
| Harness | Agentの実行制御 | Agent Loop、Planning、Tool Invocation、Context Management |
| LLM | 推論、応答生成 | GPT、Claude、Gemini |
| Sandbox | 実行されるコードの影響範囲を制限 | コンテナ、VMなどの隔離環境 |

この表は論理的な役割の分類である。実際の製品では、複数の機能が同じサービス内で提供される場合がある。また、SandboxはAgent全体の実行先にも、個別のToolの実行先にもなり得る。

## 4. Self-hostedとManaged Hosting

Agentを稼働させる方式として、Self-hostedとManaged Hostingが考えられる。

```mermaid
flowchart TB
    subgraph Self[Self-hosted]
        C1[Client] <--> S1
        subgraph I1[自社管理の実行環境]
            S1[FastAPI / Web Server] <--> A1[MAF Agent]
            A1 <--> P1[Session / Storage]
        end
        A1 <--> L1[LLM Service]
    end
    subgraph Managed[Managed Hosting]
        C2[Client] <--> S2
        subgraph I2[サービス提供者の管理環境]
            S2[Managed Endpoint] <--> A2[MAF Agent]
            A2 <--> P2[Managed Infrastructure]
        end
        A2 <--> L2[LLM Service]
    end
```

| 比較項目 | Self-hosted | Managed Hosting |
|---|---|---|
| Agentの業務ロジック | 開発者 | 開発者 |
| Webサーバー | 自社管理 | 基盤の提供機能を利用 |
| API Endpoint | 自社で設計・管理 | 基盤の提供機能を利用 |
| 認証・認可 | 自社で設計・管理 | 基盤の機能とアプリケーション側の制御を組み合わせる |
| Sessionの永続化 | 自社で実装・管理 | 基盤の対応機能を利用可能 |
| スケーリング | 自社で構成 | 基盤による管理 |
| 障害復旧 | 自社で設計 | 基盤の提供範囲と業務要件に依存 |
| カスタマイズ性 | 高い | 基盤の仕様・公開された拡張ポイントに依存 |

Self-hostedはオンプレミスに限定されない。クラウド上のVM、Webサービス、コンテナなどにAgentを配置し、自身でアプリケーションの運用を管理する形態も含まれる。インフラ自体がマネージドサービスであっても、AgentのHostingを自身で構成・運用する場合がある。

Managed Hostingによって運用負担を減らせる場合でも、業務ロジックの正しさ、業務的な認可、機密情報の利用、監査設計、処理の冪等性などの責任が自動的になくなるわけではない。

### Microsoftの公式な位置づけ

最新のMAF公式ドキュメントでは、Hosting先の選択について次のように説明している。

> This is an operational choice between Microsoft-managed Foundry Hosted Agents and self-hosting

出典：[Microsoft Learn — Hosting Agent Framework applications](https://learn.microsoft.com/en-us/agent-framework/hosting/)

2026-12-29確認時点の公式ドキュメントでは、Foundry Hosted AgentsはGAとされている。一方、PythonのSelf-hosting用パッケージにはプレリリースのものがある。このカリキュラムではMAFを既存バージョンに固定し、まずFastAPIを使用したSelf-hostedの実装から学習する。最新Hosting用パッケージの固定バージョンとの互換性は、利用時に個別に確認する。

## 5. Hosting方式と通信プロトコルは独立している

Hosting方式は「誰がどこでAgentの実行環境を運用するか」を決定する。一方、通信プロトコルは「クライアントがどのような契約に従いAgentを呼び出すか」を決定する。

| インターフェース | 主な用途 |
|---|---|
| REST API | クライアントアプリケーションからの汎用的な呼び出し |
| OpenAI Responses互換API | Responses API対応クライアントとの連携 |
| A2A（Agent-to-Agent） | 異なるAgent間の通信 |
| AG-UI | Agentとユーザーインターフェースの連携 |
| MCP（Model Context Protocol） | AgentやWorkflowの機能をToolとして公開するなどの連携 |
| Activity Protocol | Microsoft 365などの対応チャネルとの連携 |

これらは完全に代替可能な選択肢ではなく、目的や通信モデルに応じて使い分け、必要に応じて組み合わせる。Hosting先により利用できるプロトコルや機能には制約があるため、提供状況を確認する。

```mermaid
flowchart TD
    W[Web Application] <-->|REST / AG-UI| P[Protocol Adapter]
    A[Other Agent] <-->|A2A| P
    C[MCP Client] <-->|MCP| P
    P <--> M[MAF Agent / Workflow]
    M <--> L[LLM]
    M <--> T[Tools / Memory]
```

同じAgentの業務ロジックを複数のインターフェースで公開することで、クライアントの種類を変更しても業務ロジックを再利用できる構成が考えられる。これは設計例であり、すべてのプロトコルが固定バージョンのMAFで標準サポートされていることを示すものではない。

参考：[Microsoft Learn — Hosting Agent Framework applications](https://learn.microsoft.com/en-us/agent-framework/hosting/)

## 6. Foundry Hosted Agentsとは

Microsoft Foundry Hosted Agentsは、開発者が構築したコンテナ化されたAgentアプリケーションをMicrosoft管理のインフラストラクチャ上で稼働させる仕組みである。

公式ドキュメントには次の記述がある。

> Hosted agents are containerized agentic AI applications that run on Agent Service.

出典：[Microsoft Learn — Hosted agents in Foundry Agent Service](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents)

MAF以外のAgent Frameworkで作成したAgentアプリケーションも、対応するHosting契約やデプロイ条件を満たせば利用可能である。FoundryのHostingは、Agentコードが担うAgent Loopそのものを一律に置き換える仕組みではなく、Agentアプリケーションの実行環境を提供する。

```mermaid
flowchart TD
    C[Client Applications] <--> E
    subgraph F[Microsoft Foundry Hosted Agents]
        E[Managed Protocol Endpoints]
        E <--> A[MAF Agent Container]
        E <--> B[LangGraph Agent Container]
        E <--> D[Custom Agent Container]
        A --- I[Managed Infrastructure]
        B --- I
        D --- I
        I --- S[Scaling / Identity / Session Lifecycle]
    end
    A <--> L[Model Services / External Tools]
    B <--> L
    D <--> L
```

図は異なるAgentアプリケーションを配置できることを示す概念図であり、単一エンドポイントがこれらすべてを自動的に振り分けることを意味しない。実際にはデプロイやバージョン、対応プロトコルに応じてエンドポイントとルーティングを設計する。

| 管理主体 | 主な責任 |
|---|---|
| 開発者 | Agentの業務ロジック、Tool、Harnessの構成、コンテナ内容、業務的な認可や状態管理の設計 |
| Hosting基盤 | 基盤が提供するコンテナ稼働、スケーリング、プラットフォームとの連携、ライフサイクル管理 |
| LLMサービス | モデル推論、サービス側が提供するAPI機能 |

最新のMAF Hosting IntegrationではResponsesとInvocationsなどのプロトコル向けのHostingが案内されている。ただし、現在の学習用固定バージョンでの動作はまだ実機確認していない。

参考：

- [Microsoft Learn — Foundry Hosted Agents (MAF)](https://learn.microsoft.com/en-us/agent-framework/hosting/foundry-hosted-agent)
- [Microsoft Learn — Host Microsoft Agent Framework agents as Foundry hosted agents](https://learn.microsoft.com/en-us/azure/foundry/how-to/develop/framework-hosted-agents)

## 7. Hosted AgentsとHosted Shellの違い

47-2（Execution Isolation and Sandbox Architecture）で学習したHosted Shellと、Hosted Agentsを区別する。

| 比較項目 | Hosted Agents | Hosted Shell |
|---|---|---|
| Hosting対象 | Agentアプリケーション | コマンド・コードの実行環境 |
| 主な目的 | Agentをサービスとして提供する | Agentから要求されたコードやコマンドを実行する |
| Agent Loop | 配置されたAgentコード・Harnessが担う | Shell自身の役割ではない |
| 代表例 | Foundry Hosted Agents | OpenAI Hosted Shell |

AgentのHosting環境と、AgentがToolを通じて利用するSandboxは分離して設計することができる。例えば、Agentをクラウド上で稼働させながら、コード実行は別の隔離環境に委任するアーキテクチャも考えられる。

## 8. AgentをWebサービスとして提供する際の設計課題

| 観点 | 検証・設計する事項 |
|---|---|
| Agent Lifecycle | サーバー起動時にAgentを作成するか、リクエスト単位で作成するか。共有するインスタンスが状態を安全に扱えるか |
| Session Lifecycle | 会話状態を誰が生成・保持するか。Sessionと利用者の紐付けをどのように管理するか |
| Concurrency | 複数リクエストを同時に処理する際に、会話履歴やTool実行状態が混在しないか |
| Authentication | 呼び出し元が誰であるかを確認する |
| Authorization | 利用者がAgentや業務Toolでどの操作を行えるかを検証する |
| Cancellation | Clientの切断、Timeout、停止要求がAgentおよびToolの実行にどのように反映されるか |
| Persistence | プロセスやコンテナが再起動しても必要な状態を復元できるか |
| Observability | HTTPリクエスト、ユーザー、Session、Agent Run、モデル、Tool実行などを相関付けて追跡できるか |
| Deployment / Scaling | 複数のWorker・Replicaやバージョン切り替え時にも意図した動作を維持できるか |
| Failure Handling | 障害時に適切なエラーを返し、副作用のある処理の重複実行を防げるか |

### AgentインスタンスとSessionの関係

これまでの学習では、Agentの定義とAgentSessionを分けて扱ってきた。Webサービス化では、1つのAgent定義を複数のリクエストや利用者で利用する設計が考えられる。

```mermaid
flowchart TD
    U1[Client: alice] <--> API[FastAPI Application]
    U2[Client: bob] <--> API
    API <--> A[MAF Agent]
    A <--> S1[Session A: alice]
    A <--> S2[Session B: bob]
```

ただし、同一のAgentインスタンスを並行利用できるか、MiddlewareやToolの内部に共有状態が存在するか、Sessionの同時更新が安全かは実装に応じた確認が必要である。アプリケーション内のメモリにSessionを保持する設計では、WorkerやReplica間で状態が自動的に共有されるとは限らない。

また、HTTP接続が切断された際のAgentの動作についても、Webサーバーや実装によって異なるため、自動的に停止すると仮定しない。

これらは後続の48-2、48-3などで、ソースコードと実際のログを通じて確認する。

## 9. まとめ

Agentを構築すること、Agentをサービスとして配置・運用すること、Agentが要求する処理を隔離環境で実行することは、それぞれ別の役割である。

- MAFはAgentの構築、拡張、実行制御を担うフレームワークである。
- Hosting基盤はAgentアプリケーションを稼働させる環境を提供する。
- API / ProtocolはAgentと外部クライアントの通信契約を定める。
- Sandboxは実行される処理がアクセスできる範囲や影響を制限する。

**Hosting方式、通信プロトコル、Agent Framework、Harness、LLM、実行環境を論理的に分離して考えることが、交換可能性と責任分界を明確にする設計につながる。**

## 10. 参考情報

公式情報確認日：2026-12-29。公式ドキュメントは更新されることがあるため、実装時には対応バージョン・提供条件を確認する。

- [Microsoft Learn — Hosting Agent Framework applications](https://learn.microsoft.com/en-us/agent-framework/hosting/)
- [Microsoft Learn — Foundry Hosted Agents](https://learn.microsoft.com/en-us/agent-framework/hosting/foundry-hosted-agent)
- [Microsoft Learn — Hosted agents in Foundry Agent Service](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents)
- [Microsoft Learn — Host Microsoft Agent Framework agents as Foundry hosted agents](https://learn.microsoft.com/en-us/azure/foundry/how-to/develop/framework-hosted-agents)
- [Microsoft Learn — Deploy a hosted agent](https://learn.microsoft.com/en-us/azure/ai-foundry/agents/how-to/deploy-hosted-agent)