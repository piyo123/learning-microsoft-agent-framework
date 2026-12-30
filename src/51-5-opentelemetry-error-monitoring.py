import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from agent_framework import Agent, tool
from agent_framework.observability import (
    create_resource,
    enable_instrumentation,
)
from agent_framework.openai import OpenAIChatClient


class PriceServiceTimeout(Exception):
    pass


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    print(f"[TOOL] get_price({product_id})")

    if product_id == "A002":
        # 価格サービスの障害を疑似的に発生させる。
        raise PriceServiceTimeout("Simulated price service timeout.")

    return {"A001": 150000}[product_id]


def show_metrics(reader):
    print("\n=== Metrics Summary ===")

    data = reader.get_metrics_data()

    if data is None:
        return

    names = {
        "gen_ai.client.token.usage",
        "gen_ai.client.operation.duration",
        "agent_framework.function.invocation.duration",
        "app.agent.runs",
    }

    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:

                if metric.name not in names:
                    continue

                print(f"\n[METRIC] {metric.name} ({metric.unit})")

                for point in metric.data.data_points:
                    print(
                        "Attributes:",
                        dict(point.attributes or {}),
                    )

                    if hasattr(point, "count"):
                        # Histogram の測定回数・合計・平均を表示する。
                        print(f"Count: {point.count}")
                        print(f"Sum: {point.sum}")

                        if point.count:
                            print(
                                f"Average: "
                                f"{point.sum / point.count:.6f}"
                            )
                    else:
                        print(f"Value: {point.value}")


def show_spans(exporter):
    print("\n=== Trace Summary ===")

    for span in exporter.get_finished_spans():
        error_type = (span.attributes or {}).get("error.type")

        print(
            f"{span.name} | "
            f"Trace ID: {span.context.trace_id:032x} | "
            f"Status: {span.status.status_code.name} | "
            f"Error Type: {error_type}"
        )


async def main():
    resource = create_resource(service_name="maf-learning")

    # 収集した Trace と Metrics をメモリ上で保持する。
    span_exporter = InMemorySpanExporter()

    tracer_provider = TracerProvider(resource=resource)

    tracer_provider.add_span_processor(
        SimpleSpanProcessor(span_exporter)
    )

    trace.set_tracer_provider(tracer_provider)

    reader = InMemoryMetricReader()

    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[reader],
    )

    metrics.set_meter_provider(meter_provider)

    enable_instrumentation(enable_sensitive_data=False)

    # Agent の呼び出し結果と Tool の成否は別々に監視する。
    runs = metrics.get_meter(
        "maf-learning.application"
    ).create_counter(
        "app.agent.runs",
        unit="{run}",
    )

    try:
        async with AsyncOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            base_url=os.environ["AZURE_OPENAI_ENDPOINT"],
        ) as openai_client:

            chat_client = OpenAIChatClient(
                model="gpt-6.1-sol",
                async_client=openai_client,
            )

            agent = Agent(
                client=chat_client,
                name="PriceAgent",
                instructions=(
                    "get_priceを1回だけ呼び出してください。"
                    "失敗した場合は取得不可と報告し、"
                    "再試行や値の推測はしないでください。"
                    "日本語で回答してください。"
                ),
                tools=[get_price],
                default_options={"store": False},
            )

            for product_id in ("A001", "A002"):
                print(f"\n=== Agent Run: {product_id} ===")

                try:
                    response = await agent.run(
                        f"商品{product_id}の単価を"
                        "get_priceで確認してください。"
                    )

                    runs.add(1, {"outcome": "completed"})
                    print(response.text)

                except Exception as error:
                    runs.add(1, {"outcome": "exception"})
                    print(
                        "[AGENT EXCEPTION]",
                        type(error).__name__,
                    )

        show_spans(span_exporter)
        show_metrics(reader)

    finally:
        tracer_provider.shutdown()
        meter_provider.shutdown()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())