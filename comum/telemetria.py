"""
OpenTelemetry: configura o rastreamento de cada servico.

Manda os spans pro endereco em OTEL_EXPORTER_OTLP_ENDPOINT (no docker e o Jaeger).
Se a variavel nao existir, os spans sao criados mas nao vao pra lugar nenhum,
entao o servico continua funcionando sem o Jaeger.

As chamadas HTTP (requests) ja levam o cabecalho traceparent sozinhas.
Na fila o contexto vai dentro da mensagem (ver gateway e worker).
"""
import logging
import os

from opentelemetry import trace
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter


class _FiltroTrace(logging.Filter):
    # coloca o trace_id em toda linha de log, ajuda a achar o trace no Jaeger
    def filter(self, record):
        ctx = trace.get_current_span().get_span_context()
        record.trace_id = format(ctx.trace_id, "032x") if ctx.is_valid else "-"
        return True


def configurar_logs(nome):
    handler = logging.StreamHandler()
    handler.addFilter(_FiltroTrace())
    handler.setFormatter(logging.Formatter(
        f"%(asctime)s [{nome}] %(levelname)s trace=%(trace_id)s %(message)s"))
    raiz = logging.getLogger()
    raiz.handlers = [handler]
    raiz.setLevel(os.getenv("LOG_NIVEL", "INFO"))


def configurar(nome, app=None):
    nome = os.getenv("OTEL_SERVICE_NAME", nome)
    configurar_logs(nome)

    provider = TracerProvider(resource=Resource.create({"service.name": nome}))
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    elif os.getenv("OTEL_CONSOLE") == "1":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)

    RequestsInstrumentor().instrument()
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app, excluded_urls="saude")
    return trace.get_tracer(nome)


def trace_id_atual():
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
