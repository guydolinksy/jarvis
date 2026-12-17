import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from opentelemetry import metrics, trace
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings
from pymongo import MongoClient
from pymongo.write_concern import WriteConcern


class Producer(BaseModel):
    token: SecretStr = Field(min_length=24)
    sources: list[str]


class Graph(BaseModel):
    source_id: str
    tenant: str = Field(pattern=r'^[a-zA-Z0-9.-]+$')
    client_id: str
    client_secret: SecretStr
    refresh_token: SecretStr
    token: SecretStr
    user_id: str
    interval_seconds: int = Field(default=300, ge=30)


class Machine(BaseModel):
    client_id: str
    client_secret: SecretStr
    token_url: str
    scope: str = ''


def secure(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.fragment:
        raise ValueError('HTTPS URL required')
    return url.rstrip('/')


class Settings(BaseSettings):
    encryption_key: SecretStr
    mongo_url: SecretStr
    elastic_url: str
    elastic_username: str | None = None
    elastic_password: SecretStr | None = None
    elastic_ca_certs: str | None = None
    elastic_api_key: SecretStr | None = None
    public_url: str
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    admin_emails: list[str] = []
    org_id: str = 'default'
    producers: list[Producer] = []
    graph_sources: list[Graph] = []
    ingest_url: str | None = None
    librechat_url: str | None = None
    skill_clients: dict[str, Machine] = {}
    litellm_url: str | None = None
    litellm_master_key: SecretStr | None = None
    missing_key_message: str = 'Please reply with your LiteLLM API key.'
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator('public_url', 'oidc_issuer', 'ingest_url')
    @classmethod
    def validate_url(cls, url):
        return secure(url) if url else url


try:
    cfg = Settings()
except Exception:
    raise SystemExit('Invalid Jarvis environment settings. See be/README.md.') from None
cipher = Fernet(cfg.encryption_key.get_secret_value().encode())
mongo = MongoClient(cfg.mongo_url.get_secret_value(), tz_aware=True, connect=False,
                    serverSelectionTimeoutMS=8000)
db = mongo.get_database('jarvis', write_concern=WriteConcern('majority'))


def now():
    return datetime.now(timezone.utc)


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def encrypt(value):
    return cipher.encrypt(json.dumps(value).encode())


def decrypt(value):
    return json.loads(cipher.decrypt(value))


def count(name, session=None):
    db.analytics.update_one({'_id': cfg.org_id}, {'$inc': {name: 1}},
                            upsert=True, session=session)


def telemetry():
    if cfg.otel_exporter_otlp_endpoint:
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        provider = TracerProvider()
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)
        metrics.set_meter_provider(MeterProvider(
            metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())]))


tracer = trace.get_tracer('jarvis')
events = metrics.get_meter('jarvis').create_counter('jarvis.operations')
