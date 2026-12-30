# Observability Basics (概念学習のみ)

## 1. 学習目的

Microsoft Agent Framework（MAF）で構築したAgentやWorkflowの動きを、実行結果だけでなく、実行過程と状態の変化から理解するための基礎概念を整理する。

- ObservabilityとMonitoringの違い
- Logs、Metrics、Traces、Eventsの違い
- Trace、Span、Context Propagationの関係
- OpenTelemetryとMAFの役割
- 独自Middlewareによる観測と標準テレメトリーの使い分け

## 2. Observabilityとは何か

Observability（可観測性）とは、システムが外部に出力する情報から、その内部で何が起きたのかを理解できる性質である。

OpenTelemetryの公式説明：

> Observability is the ability to understand the internal state of a system by examining its outputs.

出典：[What is OpenTelemetry?][1]

AIエージェントが正しい回答を返したとしても、回答を見るだけでは、どのToolを使ったか、LLMを何回呼んだか、どこで待機したか、どこで権限が拒否されたかは分からない。

| 概念 | 主な問い | Agentでの例 |
|---|---|---|
| Monitoring | 正常に動作しているか | エラー率が閾値を超えていないか |
| Observability | なぜその動作になったのか | Toolの失敗後にどのような再試行が行われたか |
| Telemetry | 分析に利用する観測データ | 実行時間、Tool名、Span、ログなど |
| Instrumentation | 観測データを生成できるように計測を組み込むこと | Agent Runの開始・終了をSpanとして記録 |
| Governance | どのルールで運用・管理するか | Agentの権限、所有者、リスク管理 |

MonitoringとObservabilityは排他的な概念ではない。共通のTelemetryを利用でき、監視によって異常を発見し、トレースやログから原因を調べることができる。

## 3. 観測する情報の種類

| 種類 | 何を表すか | MAFにおける例 | 主な用途 |
|---|---|---|---|
| Logs | 個々の時点での記録 | Tool実行失敗の記録 | 詳細の調査 |
| Metrics | 数値による測定 | Model Request数、処理時間、トークン使用量 | 集計・傾向監視 |
| Traces | 相関・親子関係を持つ処理の流れ | Agent RunからModel Call・Tool Callへの実行関係 | 遅延・失敗箇所の特定 |
| Events | 実行中に発生した出来事を表す通知やデータ | Workflowの開始、実行状態の変化、承認要求 | 状態遷移の把握と実行制御 |

### 3-1. EventsとLogsの違い

例えばWorkflowが人間の承認を要求した場合:

- Workflow Event：アプリケーションに承認が必要なことと要求内容を通知する。
- Log：承認要求が発生したという事実を記録する。
- Trace：承認要求を発生させた操作や処理への関連を残す。
- Metric：承認要求数や待機時間などを測定する。

同じ出来事を異なる目的で観測できる。ただし、MAFの実行Eventがすべて自動的にOpenTelemetryのログやSpan Eventになるとは限らない。

MAFの実行Eventは、表示や外部入力・承認といったアプリケーション制御にも利用できる。一方、OpenTelemetryのEventは観測情報であり、Workflowを再開させる命令そのものではない。

参考：[OpenTelemetry - Signals][2]、[MAF - Workflow Events][3]

## 4. TraceとSpan

Traceは関連する処理を一つの流れとして把握するための単位であり、SpanはTraceを構成する個々の処理を表す。

### 4-1. これまでのAgent実行を例にする

商品A001の在庫と単価を確認するAgentを想定する。1回のAgent Runでも、複数のモデル呼び出しやTool実行が発生する。

```text
Trace T1
  Agent Run (root span)
    ├─ Model Request 1
    ├─ Tool: get_stock(A001)
    ├─ Model Request 2
    ├─ Tool: get_price(A001)
    └─ Model Request 3
```

これは学習用の論理モデルであり、実際のMAFのSpan名・親子関係・発生順序を断定するものではない。実際のTool Callingは並行実行される場合もある。

### 4-2. Spanに含まれる情報

| 項目 | 役割 |
|---|---|
| Trace ID | 一連のTraceを識別する |
| Span ID | 個々の処理を識別する |
| Parent Span ID | 親となる処理との関係を表す |
| Name | 計測対象の処理名 |
| Start / End Time | 開始時間・終了時間 |
| Attributes | モデル名、Tool名など処理に関連する属性 |
| Status | 処理に設定された成功・失敗などの状態 |
| Events | Span内で発生した時点付きイベント |
| Links | 別のSpanなどとの関連を表す |

Spanが終了することで処理時間を測定できる。親子Spanの時間は重複し得るため、すべてのSpanの実行時間を単純に加算して全体の所要時間とすることはできない。

また、エラー記録やStatusだけが処理の成否を完全に決定するわけではない。業務上の拒否や不十分な回答は、技術的な例外とは区別して評価する。

参考：[OpenTelemetry - Observability primer][4]

## 5. Context Propagation

同一のTraceに属する処理が複数の関数、非同期Task、プロセス、サービスをまたぐとき、Trace IDなどの情報を引き継ぐ仕組みをContext Propagationと呼ぶ。

```mermaid
flowchart LR
    C[HTTP Client] -->|Trace context| S[HTTP Server]
    S --> A[Agent Run]
    A --> M[Model Request]
    A --> T[Tool Invocation]
    T -->|Trace context if supported| D[Downstream service]
```

HTTP通信では、例えばW3C Trace Contextの `traceparent` ヘッダーを使って、呼び出し元のTrace情報を伝える。呼び出し先が対応している場合、同じTraceに紐づくSpanを生成できる。

48-3-1-1で学習したPythonの `ContextVar` は、非同期処理における実行コンテキスト固有の値の管理に利用できる。OpenTelemetryでも実行中のContextの管理が重要になるが、単にContextVarを定義するだけで、HTTPをまたいだ伝播やTraceへの関連付けが自動的に実現するわけではない。

| ID | 識別するもの |
|---|---|
| HTTP Request ID | 個別のHTTPリクエスト |
| AgentSession ID | Agentの会話状態 |
| Model Response ID | モデルサービスの応答 |
| Tool Call ID | 個別のTool呼び出し |
| Trace ID | 関連付けられた処理群 |
| Span ID | Trace中の一つの処理 |

これらは別々の識別子であり、関連付けはできるが同じ意味ではない。

Context Propagationは認証・認可ではない。外部から受け取ったTrace IDやContext情報を、ユーザーの身元や権限の根拠にはしない。また、外部サービスが内部Spanを生成・公開するとは限らず、分散トレースの観測範囲は各サービスの対応状況に依存する。

参考：[OpenTelemetry - Context propagation][5]

## 6. OpenTelemetryの役割

OpenTelemetry（OTel）は、ベンダーに依存しないTelemetryの計測・収集・処理・出力の仕組みである。監視画面や長期間の保存サービスそのものではない。

```mermaid
flowchart LR
    A[MAF / Application] --> I[Instrumentation / OTel API]
    I --> S[OTel SDK]
    S --> E[Exporter]
    E --> C[Console - learning]
    E --> O[OTel Collector - optional]
    O --> B[Observability backend]
    E -.-> B
```

| コンポーネント | 役割 |
|---|---|
| Instrumentation | AgentやToolの処理を計測する |
| OpenTelemetry API | Tracer、Meterなどを利用するための共通API |
| OpenTelemetry SDK | 計測したデータの処理、集計、サンプリングなど |
| Exporter | Telemetryをコンソールや外部の宛先に送る |
| Collector | Telemetryの受信・加工・転送を行う任意の中継基盤 |
| Backend | データの検索、保存、分析、可視化などを担う |

OTLP（OpenTelemetry Protocol）はTelemetryを転送するためのプロトコルの一つである。ローカルのConsole Exporterを使う場合、外部のCollectorやBackendは必要ない。

### Semantic Conventions

異なるフレームワークやベンダーから得られたTelemetryを比較するためには、操作名、属性の名前、値の意味を揃える必要がある。

OpenTelemetryのSemantic Conventionsは、そのための共通の取り決めである。Generative AI向けの規約もある。ただし、すべての属性が全実装で出力されるわけではなく、仕様の変更や実装差分があり得る。

参考：[OpenTelemetry - Components][6]、[MAF - observability API][7]

## 7. MAFとMiddlewareの関係

42-1ではAgent Middleware、Chat Middleware、Function Middlewareにログ出力を実装した。これにより、1回のAgent Runに複数回のChat・Tool呼び出しが含まれることを観察した。

MAFの公式Observabilityドキュメントは、次のように記載している。

> Now that your chat client and agent are instrumented, you can configure the OpenTelemetry exporters to send the telemetry data to your desired backend.

出典：[MAF - Observability][8]

| 観測方法 | 利用目的 |
|---|---|
| MAFのStreaming Event | 応答・途中経過・Workflow状態を受け取る |
| MAFの標準Telemetry | フレームワークの実行処理を標準化された方法で計測する |
| 独自Middleware・Custom Span | 標準計測の対象外となる業務判断などを補足する |
| Audit Log | 誰がどの権限で何を行ったかを記録する |

Middlewareは観測専用ではない。認可、承認、リトライ、キャッシュ、実行制御などにも利用される。一方、標準Telemetryは実行の可視化を主目的とし、認可ポリシーの実行を代替しない。

Telemetryに含まれるPrompt、回答、Toolの引数・結果、個人情報、秘密情報などの取り扱いには注意が必要である。後続の実習はダミーデータと機密情報を出力しない設定を基本とする。

なお、Traceはサンプリングなどで欠落する可能性があるため、監査記録をTraceだけに依存させない。監査の完全性・保存期間・保護策については52シリーズで扱う。

## 8. まとめ

- Observabilityは観測情報からシステム内部の動作を理解できる性質である。
- Events、Logs、Metrics、Tracesは同じ出来事を異なる目的で表現できる。
- Traceは処理間の関連を表し、Spanは個々の処理を表す。
- Context Propagationによって処理境界をまたいで観測情報を関連付けられる。
- OpenTelemetryは監視サービスではなく、計測・収集・出力を標準化する仕組みである。
- MAFの標準Telemetryを活用し、必要な範囲だけ独自計測で補足する。

## 公式参考情報

[1]: https://opentelemetry.io/docs/what-is-opentelemetry/
[2]: https://opentelemetry.io/docs/concepts/signals/
[3]: https://learn.microsoft.com/agent-framework/concepts/workflows/events
[4]: https://opentelemetry.io/docs/concepts/observability-primer/
[5]: https://opentelemetry.io/docs/concepts/context-propagation/
[6]: https://opentelemetry.io/docs/concepts/components/
[7]: https://learn.microsoft.com/en-us/python/api/agent-framework-core/agent_framework.observability
[8]: https://learn.microsoft.com/en-us/agent-framework/agents/observability

- [What is OpenTelemetry?][1]
- [Signals][2]
- [MAF Workflow Events][3]
- [Observability primer][4]
- [Context propagation][5]
- [OpenTelemetry Components][6]
- [MAF observability module][7]
- [MAF Observability][8]

公式情報確認日：2026-12-29。今回の図は概念説明のための模式図であり、MAFの実測トレースではない。
