"""OpenTelemetry spans. Without CHRONOS_OTEL_ENDPOINT the API is a no-op and nothing leaves the host."""

from opentelemetry import trace

from chronos_x.core.settings import get_settings

tracer = trace.get_tracer("chronos_x")


def setup_tracing(service: str) -> None:
    endpoint = get_settings().otel_endpoint
    if not endpoint:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(f"{endpoint}/v1/traces")))
    trace.set_tracer_provider(provider)
