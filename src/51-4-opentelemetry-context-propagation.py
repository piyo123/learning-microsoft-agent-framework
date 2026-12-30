import asyncio
import os
import sys

import httpx
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from openai import AsyncOpenAI
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.trace.propagation.tracecontext import (
    TraceContextTextMapPropagator,
)

from agent_framework import Agent, tool
from agent_framework.observability import enable_instrumentation
from agent_framework.openai import OpenAIChatClient


app = FastAPI()
propagator = TraceContextTextMapPropagator()


def setup_tracing(service_name: str):
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name})
    )

    provider.add_span_processor(
        SimpleSpanProcessor(ConsoleSpanExporter())
    )

    trace.set_tracer_provider(provider)
    return provider


@tool
def get_price(product_id: str) -> int:
    """Get the unit price in JPY."""
    return {"A001": 150000}[product_id]


@app.post("/agent/run")
async def run_agent(request: Request):
    headers = dict(request.headers)

    # HTTP ヘッダーから呼び出し元の Trace Context を復元する。
    incoming_context = propagator.extract(headers)
    parent = trace.get_current_span(incoming_context).get_span_context()

    print("[SERVER] traceparent:", headers.get("traceparent"))
    tracer = trace.get_tracer(__name__)

    # 復元した Context を親として SERVER Span を開始する。
    with tracer.start_as_current_span(
        "server.agent_run",
        context=incoming_context,
        kind=trace.SpanKind.SERVER,
    ) as span:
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
                instructions="get_priceを使用して単価を取得し、日本語で回答してください。",
                tools=[get_price],
                default_options={"store": False},
            )

            response = await agent.run(
                "商品A001の単価をget_priceで確認してください。"
            )

        return {
            "answer": response.text,
            "trace_id": f"{span.get_span_context().trace_id:032x}",
            "span_id": f"{span.get_span_context().span_id:016x}",
            "parent_span_id": f"{parent.span_id:016x}" if parent.is_valid else None,
        }


async def run_client():
    tracer = trace.get_tracer(__name__)

    async with httpx.AsyncClient(trust_env=False, timeout=60.0) as client:
        for propagate in (False, True):
            print(f"\n=== Propagation: {propagate} ===")

            with tracer.start_as_current_span(
                "client.agent_request",
                kind=trace.SpanKind.CLIENT,
            ) as span:
                context = span.get_span_context()
                trace_id = f"{context.trace_id:032x}"
                span_id = f"{context.span_id:016x}"
                headers = {}

                # 現在の Trace Context をHTTPヘッダーへ書き込む。
                if propagate:
                    propagator.inject(headers)

                print("[CLIENT] Trace ID:", trace_id)
                print("[CLIENT] Span ID:", span_id)
                print("[CLIENT] Headers:", headers)

                response = await client.post(
                    "http://127.0.0.1:8000/agent/run",
                    headers=headers,
                )
                response.raise_for_status()
                result = response.json()

                print("[SERVER RESULT]", result)
                same_trace = trace_id == result["trace_id"]
                same_parent = span_id == result["parent_span_id"]

                print("Same Trace:", same_trace)
                print("Parent Span Linked:", same_parent)
                print("[STATUS]", "PASS" if (
                    same_trace == propagate
                    and same_parent == propagate
                ) else "FAIL")


if __name__ == "__main__":
    load_dotenv()

    if len(sys.argv) != 2 or sys.argv[1] not in ("server", "client"):
        raise SystemExit("Usage: python 51-4-opentelemetry-context-propagation.py server|client")

    mode = sys.argv[1]
    provider = setup_tracing(f"maf-{mode}")

    try:
        if mode == "server":
            enable_instrumentation(enable_sensitive_data=False)
            uvicorn.run(app, host="127.0.0.1", port=8000)
        else:
            asyncio.run(run_client())
    finally:
        provider.shutdown()
