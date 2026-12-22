"""Trazas de LangChain y LangGraph a Phoenix por OpenTelemetry."""
import os


def configurar():
    if os.getenv("PHOENIX_ENABLED", "true").lower() != "true":
        return None
    # Se importan acá para no cargar OpenTelemetry cuando las trazas están apagadas (tests, CI).
    from phoenix.otel import register
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON
    from openinference.instrumentation.langchain import LangChainInstrumentor
    provider = register(
        project_name=os.getenv("PHOENIX_PROJECT", "pe7-tienda"),
        endpoint=os.getenv("PHOENIX_ENDPOINT", "http://127.0.0.1:6006/v1/traces"),
        protocol="http/protobuf", batch=True, verbose=False, set_global_tracer_provider=False,
        sampler=ALWAYS_ON,  # Para la demo se conserva cada una de las cinco ejecuciones.
    )
    LangChainInstrumentor().instrument(tracer_provider=provider)
    return provider


def cerrar(provider):
    if provider is not None:
        from openinference.instrumentation.langchain import LangChainInstrumentor
        LangChainInstrumentor().uninstrument()
        provider.force_flush()
        provider.shutdown()
