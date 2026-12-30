import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI
from opentelemetry import trace
from opentelemetry.sdk.trace.export import ConsoleSpanExporter

from agent_framework import Agent, tool
from agent_framework.observability import configure_otel_providers
from agent_framework.openai import OpenAIChatClient


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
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

    # アプリケーション起動時に一度だけ設定する。
    # 今回は Trace のみを標準出力に Export し、機微情報の収集を無効にする。
    configure_otel_providers(
        service_name="maf-learning",
        enable_sensitive_data=False,
        enable_console_exporters=False,
        exporters=[ConsoleSpanExporter()],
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
                    "get_priceを1回使用して商品単価を取得し、"
                    "取得結果に基づき日本語で回答してください。"
                ),
                tools=[get_price],
                default_options={"store": False},
            )

            question = "商品A001の単価をget_priceで確認してください。"
            print(f"=== User Input ===\n{question}")

            # Middleware を追加せず、MAF 標準の Instrumentation で観測する。
            response = await agent.run(question)

            print("\n=== Final Agent Response ===")
            print(response.text)
    finally:
        # バッチ処理で待機中の Span を、プロセス終了前に Export する。
        print("\n=== Flush Pending Spans ===")
        flushed = trace.get_tracer_provider().force_flush()
        print(f"Flush completed: {flushed}")


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
