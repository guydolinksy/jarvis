import hashlib
from ipaddress import IPv6Address
import json
import re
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


def http_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.username is not None or parsed.port == 0 or '#' in url
            or '\\' in url or any(c.isspace() or ord(c) < 32 for c in url)):
        raise ValueError('Expected an HTTP or HTTPS URL without userinfo or fragment')
    return url.rstrip('/')


HOST_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


def internal_origin(value):
    """Validate a bare origin without rewriting its host or optional port."""
    parts = urlsplit(value)
    if (parts.scheme not in ('http', 'https') or not parts.hostname
            or parts.username is not None or parts.port == 0
            or value != f'{parts.scheme}://{parts.netloc}'
            or parts.netloc.endswith(':') or '%' in parts.netloc):
        raise ValueError('Expected an exact internal service origin')
    host = parts.hostname
    if ':' in host:
        IPv6Address(host)
        authority = f'[{host}]'
    else:
        if len(host) > 253 or not all(HOST_LABEL.fullmatch(label) for label in host.split('.')):
            raise ValueError('Invalid internal service hostname')
        authority = host
    if parts.port is not None:
        authority += f':{parts.port}'
    if parts.netloc.lower() != authority:
        raise ValueError('Invalid internal service authority')
    return value


class Settings(BaseSettings):
    jarvis_local_http: bool = False
    encryption_key: SecretStr
    mongo_url: SecretStr
    elastic_url: str
    elastic_username: str | None = None
    elastic_password: SecretStr | None = None
    elastic_api_key: SecretStr | None = None
    public_url: str
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_admin_group: str = ''
    oidc_groups_claim: str = Field(default='groups', pattern=r'\S')
    scim_managed: bool = False
    org_id: str = 'default'
    producers: list[Producer] = []
    graph_sources: list[Graph] = []
    ingest_url: str | None = None
    librechat_url: str | None = None
    worker_tokens: dict[str, SecretStr] = {}
    librechat_api_url: str | None = None
    librechat_internal_url: str | None = None
    jibre_url: str | None = None
    jibre_token: SecretStr | None = None
    jarvis_mcp_token: SecretStr | None = None
    jabber_config_token: SecretStr | None = None
    jabber_mcp_token: SecretStr | None = None
    jabber_mcp_url: str | None = None
    jabber_hosts: list[str] = []
    mattermost_url: str | None = None
    directory_url: str | None = None
    directory_token: SecretStr | None = None
    directory_interval: int = Field(default=60, ge=10, le=3600)
    librechat_mongo_url: SecretStr | None = None
    librechat_endpoint: str | None = None
    librechat_model: str | None = None
    skill_clients: dict[str, Machine] = {}
    litellm_url: str | None = None
    litellm_master_key: SecretStr | None = None
    missing_key_message: str = 'Add your personal LiteLLM key in Jarvis Settings, then retry.'
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator('librechat_api_url', 'jibre_url', 'jabber_mcp_url',
                     'ingest_url', 'librechat_internal_url')
    @classmethod
    def internal_service(cls, url, info):
        if not url:
            return None
        if info.field_name == 'jabber_mcp_url':
            if not url.endswith('/mcp'):
                raise ValueError('Expected Jabber MCP endpoint at /mcp')
            internal_origin(url[:-4])
            return url
        return internal_origin(url.removesuffix('/'))

    @field_validator('litellm_url')
    @classmethod
    def validate_litellm(cls, url):
        if not url:
            return None
        parts = urlsplit(url)
        if parts.username is not None or parts.query:
            raise ValueError('Expected LiteLLM base without credentials or query')
        return http_url(url)

    @field_validator('public_url')
    @classmethod
    def validate_public_url(cls, url):
        return http_url(url)

    @field_validator('librechat_url')
    @classmethod
    def chat_base(cls, url, info):
        if url is None:
            return None
        public = info.data.get('public_url', '')
        if info.data.get('jarvis_local_http') and public.startswith('http://'):
            if url != public + '/chat':
                raise ValueError('Local LibreChat must use PUBLIC_URL followed by /chat')
            return url
        return http_url(url)

    @property
    def shared_oidc(self):
        return (self.jarvis_local_http and self.public_url.startswith('http://')
                and self.librechat_url == self.public_url + '/chat')

    @field_validator('oidc_issuer', 'directory_url', 'mattermost_url')
    @classmethod
    def validate_url(cls, url):
        return http_url(url) if url else url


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
