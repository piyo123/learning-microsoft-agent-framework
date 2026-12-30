import asyncio
import json
import os
import sys

from datetime import datetime, timezone
from dotenv import load_dotenv
from openai import AsyncOpenAI

from opentelemetry import trace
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


@tool
def get_price(product_id: str, reference: str) -> dict:
    """Get a demo product price using a supplied reference."""
    price = {"A001": 150000}[product_id]

    # 監査ログには必要な業務情報だけを明示的に記録する。
    context = trace.get_current_span().get_span_context()

    audit = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "actor": "demo-user",
        "action": "read_price",
        "product_id": product_id,
        "result": "SUCCESS",
        "trace_id": f"{context.trace_id:032x}",
        "span_id": f"{context.span_id:016x}",
    }

    print("[AUDIT]", json.dumps(audit, ensure_ascii=False))

    # reference やダミー結果は監査ログには含めない。
    return {
        "price": price,
        "note": "DEMO_TOOL_RESULT",
    }


async def main(sensitive: bool):
    exporter = InMemorySpanExporter()

    provider = TracerProvider(
        resource=create_resource(
            service_name="maf-learning"
        )
    )

    provider.add_span_processor(
        SimpleSpanProcessor(exporter)
    )

    trace.set_tracer_provider(provider)

    # MAF の機微情報収集を切り替える。
    enable_instrumentation(
        enable_sensitive_data=sensitive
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
                    "get_priceを1回だけ呼び出し、"
                    "取得した価格のみを日本語で回答してください。"
                ),
                tools=[get_price],
                default_options={"store": False},
            )

            print("Sensitive Data:", sensitive)

            response = await agent.run(
                "商品A001の単価を確認してください。"
                "get_priceにreference='DEMO_TOOL_ARGUMENT'"
                "を渡してください。"
                "学習用メモ: DEMO_USER_PROMPT"
            )

            print("\n=== Final Response ===")
            print(response.text)

        print("\n=== Trace Inspection ===")

        fields = (
            "gen_ai.input.messages",
            "gen_ai.output.messages",
            "gen_ai.system_instructions",
            "gen_ai.tool.call.arguments",
            "gen_ai.tool.call.result",
        )

        for span in exporter.get_finished_spans():
            attributes = span.attributes or {}

            print(f"\n[SPAN] {span.name}")
            print(f"Trace ID: {span.context.trace_id:032x}")
            print(f"Span ID: {span.context.span_id:016x}")

            # 生の属性値は表示せず、
            # 存在とダミーマーカーだけ確認する。
            for field in fields:
                if field in attributes:
                    print(f"Captured: {field}")

            serialized = span.to_json()

            for marker in (
                "DEMO_USER_PROMPT",
                "DEMO_TOOL_ARGUMENT",
                "DEMO_TOOL_RESULT",
            ):
                print(f"{marker}: {marker in serialized}")

    finally:
        provider.shutdown()


if __name__ == "__main__":
    load_dotenv()

    if len(sys.argv) != 2 or sys.argv[1] not in ("off", "on"):
        raise SystemExit(
            "Specify off or on (dummy data only)."
        )

    asyncio.run(main(sensitive=sys.argv[1] == "on"))