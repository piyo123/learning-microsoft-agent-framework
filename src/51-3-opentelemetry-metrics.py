import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI
from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    ConsoleMetricExporter,
    InMemoryMetricReader,
)

from agent_framework import Agent, tool
from agent_framework.observability import create_resource, enable_instrumentation
from agent_framework.openai import OpenAIChatClient


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product."""
    price = {"A001": 150000, "A002": 35000}[product_id]
    print(f"[TOOL] get_price({product_id}) = {price}")
    return price


async def main():

    # 今回は定期 Export を行わず、実行終了時に1回だけ Metrics を収集する。
    reader = InMemoryMetricReader()
    exporter = ConsoleMetricExporter()
    provider = MeterProvider(
        resource=create_resource(service_name="maf-learning"),
        metric_readers=[reader],
    )
    metrics.set_meter_provider(provider)

    # 手動で設定した MeterProvider に対し、MAF 標準 Instrumentation を有効にする。
    # Trace 用 Provider や外部への Exporter は設定しない。
    enable_instrumentation(enable_sensitive_data=False)

    meter = metrics.get_meter("maf-learning.application")
    completed_runs = meter.create_counter(
        "app.agent.runs.completed",
        unit="{run}",
        description="Number of completed application agent runs",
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

            # 同じ Agent で独立した実行を2回行い、Metrics の累積を観察する。
            for number in range(1, 3):
                print(f"\n=== Agent Run #{number} ===")
                response = await agent.run("商品A001の単価をget_priceで確認してください。")
                print(response.text)

                # Agent 実行が例外なく戻るたびに独自の Counter を加算する。
                completed_runs.add(1, {"app.agent.name": "PriceAgent"})

        print("\n=== Metrics Snapshot ===")
        # Reader が現在までの測定値を集約して取得し、Exporter が JSON で出力する。
        data = reader.get_metrics_data()
        if data is not None:
            print("Export result:", exporter.export(data))
        else:
            print("No metrics collected.")
    finally:
        provider.shutdown()
        exporter.shutdown()


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(main())
