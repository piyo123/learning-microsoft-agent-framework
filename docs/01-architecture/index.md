# 第01章 概念とアーキテクチャ

<sub>Created: 2026-12-30 · Last updated: 2026-12-30</sub>

## 1. 学習目的

本章では、AI エージェントを構成する要素と、その役割・責任分界を整理します。Microsoft Agent Framework（以下、MAF）の API を学ぶ前に、AI モデルの呼び出しと Agent の実行の違い、そして Workflow、Harness、外部システムとの関係を理解することを目的とします。

- AI モデル、Chat Client、Agent、Tool のそれぞれの役割を理解する。
- AI モデルが Tool の実行を要求することと、アプリケーション側で Tool を実行することを区別する。
- Agentによる動的な判断と Workflow による明示的な処理制御を使い分ける。
- Agentの実行を支える Harness、外部システムとの連携を担う MCP、実行環境を提供するクラウドサービスの責務を理解する。

本章は**概念学習**です。具体的な API の使い方と実行結果は、第02章以降で扱います。

## 2. AI エージェントを構成する要素

### 2-1. AI モデルと Agent の違い

LLM（Large Language Model）は、入力された情報をもとに推論し、応答や Tool の実行要求などを生成する言語モデルです。

本章では、[Home](../index.md) で定義したとおり、API を通じて利用するモデルを「AI モデル」と表記します。

Agentは AI モデルを利用し、指示に従って必要な情報を取得したり、Tool を利用したりしながらタスクを進めるソフトウェアです。AI モデルだけで完結する応答もあれば、外部システムとのやり取りを必要とするタスクもあります。

Microsoft Learnでは、Agent の構成について次のように説明しています。

> a model or remote-agent connection, instructions, tools, middleware, context providers, and session state behind a consistent run interface.

出典：[Microsoft Learn — Agent concepts](https://learn.microsoft.com/en-us/agent-framework/concepts/agents/)

MAFは、これらの構成要素を共通の Agent インターフェースを通じて利用できるようにします。すべての Agent が同じ実行機能を持つわけではなく、接続先の AI モデルや Agent の種類、設定によって利用できる機能は異なります。

### 2-2. 構成要素と責任分界

| 構成要素 | 役割 |
| --- | --- |
| Application | ユーザー入力の受付、Agent の呼び出し、結果の表示、業務上の制御を行う。 |
| Agent | 指示、Tool、実行時のコンテキストなどを組み合わせてタスクを実行する。 |
| Instructions | Agent に期待する役割、行動方針、回答形式などを定義する。 |
| Chat Client | AI モデルサービスとの接続を担う。AI モデルへのリクエストとレスポンスを扱い、対応する構成では Tool 呼び出しの反復処理も担う。 |
| AI モデル | 入力に基づく推論、応答の生成、Tool 使用の判断や引数の生成を行う。 |
| Tool | 情報取得、計算、外部 API の呼び出しなど、実際の処理を行うための機能。 |
| Session | Agent の実行間で会話や関連する状態を扱うための単位。 |
| Context Provider | 会話履歴、Memory、検索結果、追加指示などの情報を Agent の実行コンテキストへ提供する。 |
| Middleware | Agent 実行、AI モデル呼び出し、Tool 実行などの処理に介入し、検証、認可、ログ記録、エラー処理などを行う。 |
| Harness | Agent の実行を支える仕組み。必要な構成要素を組み合わせ、複数ステップのタスクを進める。 |
| Workflow | Agent や関数などを連携させ、処理順序、分岐、並列処理、状態遷移などを制御する。 |

### 2-3. Direct Chat と Agent の実行の違い

AI モデルの応答を取得するだけであれば、必ずしも Agent を作成する必要はありません。利用する API によって、次のような構成が考えられます。

| 比較項目 | AI モデル API の直接呼び出し | MAF の Chat Client を直接利用 | MAF の Agent を利用 |
| --- | --- | --- | --- |
| 呼び出し元 | Application | Application | Application |
| AI モデルへの接続 | プロバイダーの SDK など | MAF の Chat Client | Agent が利用する Chat Client |
| 指示・メッセージ | Application が組み立てる | Application が組み立てる | Agent に指示を設定し、実行時の入力を渡す |
| 会話状態・追加コンテキスト | API の機能や Application の実装に依存 | Application や Client の設定に依存 | Session や Context Provider を利用する構成が可能 |
| Tool の実行 | API 側の機能または Application 自体で実装 | Client や Tool の設定によって利用可能 | 登録された Tool を使用する構成が可能 |
| 適用例 | 単純な推論、分類、文章生成 | 共通の AI モデル接続インターフェースでの推論 | 状態や Tool を利用したタスク処理 |

本サイトで使用する Azure OpenAI v1 API への接続を例にすると、概念的には次の 3 つの経路になります。

```mermaid
flowchart TD
    subgraph APP["Application 内の処理"]
        A["① AI モデル API を直接利用"]
        B["② MAF Chat Client を直接利用"]
        C["③ MAF Agent を利用"]
        G["Agent"]
        CC["OpenAIChatClient"]
        SDK["OpenAI SDK（AsyncOpenAI）"]
        A --> SDK
        B --> CC
        C --> G
        G --> CC
        CC --> SDK
    end
    SDK <-->|API リクエスト・レスポンス| M["Azure OpenAI（AI モデルサービス）"]
```

第02章では②と③を実際に比較します。現行のソースコードは、[01-hello-agent.py](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/src/01-hello-agent.py) と [03-direct-chat-client.py](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/src/03-direct-chat-client.py) を参照してください。どちらも同じ AI モデル接続方式を使用していますが、前者は Agent を経由し、後者は MAF の Chat Client を直接呼び出しています。③の構成を選択するだけで、あらゆる状態管理や Tool が自動的に利用可能になるわけではありません。

## 3. AI モデルと Tool の実行

### 3-1. Function Calling

Function Callingは、AI モデルが利用可能な Tool の定義をもとに、必要な処理の実行を要求する仕組みです。

例えば、商品 ID から在庫数を調べる場合、AI モデルは在庫情報を自ら保持しているのではなく、在庫を照会する Tool を使う必要があると判断できます。

Function Toolを Agent に登録した場合の代表的な処理を、以下のシーケンス図に示します。

```mermaid
sequenceDiagram
    participant U as User
    participant A as Application
    participant G as Agent
    participant C as Chat Client
    participant M as AI モデル（API 経由）
    participant T as Function Tool

    U->>A: 商品 ID A001 の在庫を確認
    A->>G: Agent を実行
    G->>C: 指示・入力・Tool 定義
    C->>M: AI モデル呼び出し
    M-->>C: Tool 実行要求（get_stock、product_id）
    C->>T: 引数の検証・必要な制御後に関数を実行
    T-->>C: 在庫照会結果
    C->>M: Tool 実行結果を渡す
    M-->>C: 回答を生成
    C-->>G: Agent 実行結果
    G-->>A: 応答
    A-->>U: 回答を表示
```

図は、AI モデルが 1 回の Tool 実行を要求し、ローカルの Function Tool が成功する場合の概念的なシーケンスです。実際には Tool の要求がない場合や、複数回の要求、承認待ち、エラーなどもあります。

Pythonの標準的な Agent と Chat Client の構成では、Microsoft Learn は Agent と Chat Client を異なる構成要素として説明しており、Chat Client の Function Invocation が Tool 呼び出しのループを担います。

> Handles tool calling loop, invoking Function Middleware + Telemetry per tool call

出典：[Microsoft Learn — Agent pipeline architecture](https://learn.microsoft.com/en-us/agent-framework/concepts/agents/agent-pipeline)

重要なのは、**AI モデルが Tool の実行を要求することと、Tool を実際に実行することは別の処理である**という点です。上の構成では、Tool の実行主体は Application 側のランタイムです。言語モデルそのものが Python 関数を直接実行するわけではありません。外部の Agent Runtime やプロバイダーが提供する Hosted Tool では、実行場所と責任分界が異なることがあります。

第03章では [04-function-tool.py](https://github.com/piyo123/learning-microsoft-agent-framework/blob/main/src/04-function-tool.py) を使用した在庫照会の実装を扱います。

### 3-2. Function Tool と MCP

外部システムの情報や処理を Agent から利用する方法には、Application 内に Function Tool を実装する方法と、MCP（Model Context Protocol）を通じて外部の MCP Server に接続する方法などがあります。

| 比較項目 | Function Tool | MCP による連携 |
| --- | --- | --- |
| Tool の実装 | Application 内の関数など | MCP Server が提供する機能 |
| Tool の定義 | 関数の型・説明などから定義 | MCP Server から取得した Tool 定義など |
| 実行要求 | Application 側のランタイムが関数を実行 | MCP Client が MCP Server に要求を送信し、Server 側で対応する処理を行う |
| 再利用 | ライブラリ化や API 化などによって再利用 | MCP 対応の異なる Application から接続可能 |

MCPは、コンテキストや Tool などを外部のシステムと交換するためのプロトコルであり、Agent の推論やタスク実行全体を制御する Framework ではありません。MCP を利用する際も、Tool を使うかどうかの判断、認可、実行結果の利用などは各実行環境の責任です。

出典：[Model Context Protocol — Architecture overview](https://modelcontextprotocol.io/docs/learn/architecture)

MCPによる接続と Tool Discovery は第06章で扱います。

## 4. Agent、Harness、Workflow の使い分け

### 4-1. Agent と Harness

Harnessは、AI モデルを利用したタスク実行を支える仕組みです。MAF では、既存の Agent、Chat Client、Context Provider、Middleware などを組み合わせて Harness Agent を構成できます。

例えば、以下のような機能を組み合わせることで、単純な応答生成よりも複雑なタスクを扱うことができます。

- 計画の作成、進捗・Todo の管理
- Sessionと Memory による状態の管理、コンテキスト圧縮
- Toolの実行に対する承認や実行制御
- 実行状況を把握するための Observability
- 完了条件まで Agent を再実行する Agent Loop（任意）

Homeで示したとおり、MAF の Agent Loop 機能は Agent を再実行する仕組みであり、1 回の Agent 実行内で行われる AI モデル・Tool 呼び出しのループとは異なります。Harness の構成要素や既定で有効になる機能は、実装や利用バージョンによって異なります。

出典：[Microsoft Learn — Agent Harness](https://learn.microsoft.com/en-us/agent-framework/concepts/harness)、[Agent looping](https://learn.microsoft.com/en-us/agent-framework/agents/looping)

### 4-2. Agent と Workflow

Microsoft Learnでは、Workflow を次のように説明しています。

> Agent Framework workflows define explicit, inspectable execution paths for coordinating code, agents, state, events, and human input.

出典：[Microsoft Learn — Workflow concepts](https://learn.microsoft.com/en-us/agent-framework/concepts/workflows/)

Workflowは、開発者が定義した経路に従って、Agent や関数などの実行を制御するために使用します。MAF のグラフベースの Workflow では、Executor が処理を担い、Edge が Executor 間のデータの受け渡しと経路を定義します。

| 比較項目 | Agent | Workflow |
| --- | --- | --- |
| 主な役割 | 指示やタスクに基づいて判断・応答する | 処理経路を明示的に制御する |
| 次の処理の決定 | AI モデルによる動的な判断を利用できる | 開発者が定義した処理経路や分岐条件に基づく |
| 処理単位 | AI モデル呼び出し、Tool の利用など | Agent、関数、別の Workflow など |
| 適用例 | 問い合わせ内容の分類、回答案作成 | 承認フロー、並列処理、エラー時の経路制御 |

Workflowの中でも Agent による動的な判断を利用できます。その判断結果を分岐条件の入力とすることで、非定型的な判断と明示的な業務処理を組み合わせることが可能です。

### 4-3. 業務アプリケーションへの適用例

社内問い合わせ対応を例として、問い合わせ内容の分類、情報検索、回答案の作成、承認、返信を組み合わせた処理を考えます。

```mermaid
flowchart TD
    U["問い合わせ受付"] --> C["Agent：問い合わせの分類"]
    C --> R["関数：権限を確認し資料を検索"]
    R --> F{"回答に必要な情報があるか"}
    F -->|ない| X["担当者へ引き継ぐ"]
    F -->|ある| A["Agent：根拠に基づき回答案を作成"]
    A --> V{"関数：業務ルール上、承認が必要か"}
    V -->|必要| H["担当者による承認"]
    H --> D{"承認結果"}
    D -->|承認| S["関数：回答を送信"]
    D -->|拒否| X
    V -->|不要| S
```

| 処理 | 実行主体・役割 |
| --- | --- |
| 問い合わせ分類 | Agent が自然言語の問い合わせを解釈する。 |
| 権限確認・資料検索 | 関数や検索サービスが、ユーザーの権限に応じた資料を取得する。 |
| 回答案作成 | Agent が検索結果などをもとに文章を生成する。 |
| 承認要否の判定 | Application の業務ルールに基づいて判定する。 |
| 承認 | 必要に応じて人が確認し、承認または拒否する。 |
| 回答の送信 | 関数が承認状態などの条件を確認して実行する。 |
| 処理経路の制御 | Workflow が上記の処理をつなぎ、分岐を制御する。 |

この例は設計上の責任分界を説明するための仮想的な業務フローであり、本章で実装・実行したものではありません。第16章では、これに関連する要素を組み合わせた統合 Agent の実装を扱います。

## 5. MAF と実行基盤の違い

### 5-1. 開発フレームワーク、AI モデルサービス、Agent 実行基盤

MAFは Application や Agent を開発するためのフレームワークであり、それ自体がクラウドサービスや AI モデルであるわけではありません。また、Microsoft Foundry Agent Service は MAF と同一の製品ではありません。

Microsoft Learnでは、Foundry Agent Service を次のように説明しています。

> Foundry Agent Service is a managed platform for building, deploying, and scaling AI agents.

出典：[Microsoft Learn — Agents in Microsoft Foundry](https://learn.microsoft.com/en-us/azure/foundry/agents/overview)

| レイヤー | 代表例 | 主な役割 |
| --- | --- | --- |
| AI モデルサービス | Azure OpenAI など | AI モデルによる推論を API で提供する。 |
| Agent 開発フレームワーク | Microsoft Agent Framework | Agent や Workflow のロジックを開発する。 |
| Agent 実行環境 | ローカルプロセス、独自の API サーバー、Foundry Hosted Agents など | 開発した Agent を実際に配置・実行する。 |
| マネージド Agent サービス | Foundry Agent Service の Prompt Agents など | Agent の定義に基づいてサービス側で実行を管理する。 |
| ガバナンス・運用 | ID、認可、監査、テレメトリー、ライフサイクル管理など | 実行を制御し、利用状況やリスクを管理する。 |

これらは排他的な製品分類ではなく、責務を理解するための分類です。例えば Foundry Hosted Agents では、MAF などで開発したコードを Foundry の管理する実行環境に配置できます。一方、ローカルの Application から MAF を用いて Azure OpenAI の AI モデルを呼び出すこともできます。

MAFを利用するだけで、Foundry のホスティング、企業向けの ID 管理、監査などが自動的に有効になるわけではありません。実行環境や連携先ごとに構成する必要があります。

## 6. 設計上の考慮事項

AI エージェントを用いる業務システムでは、すべての処理を AI モデルに任せる必要はありません。

| 観点 | 設計上の考え方 |
| --- | --- |
| 確定的な処理と非定型的な判断 | ルールで確定できる処理は関数や Workflow で実装し、意味の解釈や柔軟な判断を必要とする処理に Agent を利用する。 |
| 認証・認可 | Agent の指示だけに依存せず、実行側で利用者・実行主体の権限を確認する。 |
| 人による承認 | 重要な外部操作では、必要に応じて承認を取得し、拒否された場合は実行しない。 |
| 状態管理 | 会話状態、業務上の処理状態、外部 Memory を区別し、保存先と寿命を決める。 |
| 実行制御 | 反復回数、実行時間、利用する Tool、実行予算などに上限や制約を設ける。 |
| エラー・再実行 | 外部システムへの書き込みなどでは、安全に再実行できるか、重複処理を防ぐ方法があるかを検討する。 |
| Observability | Agent 実行、AI モデル呼び出し、Tool 実行、承認、エラーなどを適切に記録し、必要な範囲で追跡できるようにする。 |

## 7. 学習ポイント

- AI モデルは推論や応答生成を担い、Agent は AI モデル、指示、Tool、状態などを組み合わせてタスクを実行する。
- Chat Clientのみを利用して AI モデルに応答を求めることと、Agent としてタスクを実行することには責務の違いがある。
- AI モデルによる Tool 実行の要求と、ランタイムによる実際の処理は区別する。
- Harnessは Agent の実行を支える構成であり、Agent Loop そのものではない。
- Workflowで定義する業務上の経路制御と、Agent による動的な判断を組み合わせることができる。
- MAFは開発フレームワークであり、MCP は連携プロトコル、Foundry Agent Service は関連するマネージドプラットフォームである。

第02章では、これらのうち Chat Client と Agent の最小構成から実際のコードを作成し、動作を確認します。

## 参考 URL

- [Microsoft Learn — Microsoft Agent Framework](https://learn.microsoft.com/en-us/agent-framework/overview/)
- [Microsoft Learn — Agent concepts](https://learn.microsoft.com/en-us/agent-framework/concepts/agents/)
- [Microsoft Learn — Agent pipeline architecture](https://learn.microsoft.com/en-us/agent-framework/concepts/agents/agent-pipeline)
- [Microsoft Learn — Using function tools with an agent](https://learn.microsoft.com/en-us/agent-framework/agents/tools/function-tools)
- [Microsoft Learn — Agent Harness](https://learn.microsoft.com/en-us/agent-framework/concepts/harness)
- [Microsoft Learn — Agent looping](https://learn.microsoft.com/en-us/agent-framework/agents/looping)
- [Microsoft Learn — Workflow concepts](https://learn.microsoft.com/en-us/agent-framework/concepts/workflows/)
- [Model Context Protocol — Architecture overview](https://modelcontextprotocol.io/docs/learn/architecture)
- [Microsoft Learn — Agents in Microsoft Foundry](https://learn.microsoft.com/en-us/azure/foundry/agents/overview)
