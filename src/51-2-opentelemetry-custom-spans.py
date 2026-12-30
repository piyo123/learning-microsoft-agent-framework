import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI
from opentelemetry import trace
from opentelemetry.sdk.trace.export import ConsoleSpanExporter

from agent_framework import Agent, tool
from agent_framework.observability import configure_otel_providers
from agent_framework.openai import OpenAIChatClient


def show_current_span(label: str) -> None:
    # 現在の実行コンテキストに設定されている Span を取得する。
    context = trace.get_current_span().get_span_context()

    if context.is_valid:
        print(f"[{label}] Trace ID: {context.trace_id:032x}")
        print(f"[{label}] Span ID:  {context.span_id:016x}")
    else:
        print(f"[{label}] No active span")


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    show_current_span("TOOL CONTEXT")
    price = {"A001": 150000, "A002": 35000}[product_id]
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


async def main():
    # この実験ではテレメトリーを外部の Collector 等へ送信しない。
    # MAF は環境変数からも Exporter を設定するため、既存の送信先設定を確認する。
    endpoint_settings = (
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
        "VS_CODE_EXTENSION_PORT",
    )
    if any(os.getenv(key) for key in endpoint_settings):
        raise RuntimeError("Remove OTLP/VS Code exporter endpoint settings for this console-only example.")

    configure_otel_providers(
        service_name="maf-learning",
        enable_sensitive_data=False,
        enable_console_exporters=False,
        exporters=[ConsoleSpanExporter()],
    )

    # MAF とは別に、アプリケーション自身の Instrumentation Scope を指定する。
    tracer = trace.get_tracer("maf-learning.application")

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
                    "get_priceを1回使用して商品単価を取得し、"
                    "取得結果に基づき日本語で回答してください。"
                ),
                tools=[get_price],
                default_options={"store": False},
            )

            question = "商品A001の単価をget_priceで確認してください。"
            print(f"=== User Input ===\n{question}")

            show_current_span("BEFORE APPLICATION SPAN")

            # アプリケーション独自の Span を作り、現在の Span として設定する。
            # この中で開始する Agent の Span は、現在のコンテキストを引き継ぐ。
            with tracer.start_as_current_span("app.price_lookup") as span:
                span.set_attribute("app.operation", "price_lookup")
                span.add_event("app.agent.started")

                show_current_span("BEFORE AGENT RUN")
                response = await agent.run(question)
                show_current_span("AFTER AGENT RUN")

                span.add_event("app.agent.completed")

                print("\n=== Final Agent Response ===")
                print(response.text)

            # with ブロック終了後は、以前の Span コンテキストに戻る。
            show_current_span("AFTER APPLICATION SPAN")
    finally:
        print("\n=== Flush Pending Spans ===")
        print(f"Flush completed: {trace.get_tracer_provider().force_flush()}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
