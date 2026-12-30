from functools import partial
from ipaddress import IPv6Address
import re
from datetime import datetime, timezone
from typing import Literal, cast
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from jarvis_common.codec import decrypt as decode, digest, encrypt as encode
from jarvis_common.mongo import JarvisDatabase
from opentelemetry import metrics, trace
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings
from pymongo import MongoClient
from pymongo.write_concern import WriteConcern

from .adapters.urls import http_url


class Producer(BaseModel):
    token: SecretStr = Field(min_length=24)
    sources: list[str]


class Machine(BaseModel):
    client_id: str
    client_secret: SecretStr
    token_url: str
    scope: str = ''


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
    jarvis_s3_endpoint: str | None = None
    jarvis_s3_sts_endpoint: str | None = None
    jarvis_s3_role_arn: str | None = Field(default=None, pattern=r'^arn:aws(?:-us-gov|-cn)?:iam::[0-9]{12}:role/[a-zA-Z0-9+=,.@_/-]+$')
    jarvis_s3_region: str = 'us-east-1'
    jarvis_s3_bucket: str = Field(default='jarvis-private', pattern=r'^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$')
    jarvis_s3_access_key: SecretStr | None = None
    jarvis_s3_secret_key: SecretStr | None = None
    elastic_url: str | None = None
    elastic_ca_certs: str | None = None
    elastic_username: str | None = None
    elastic_password: SecretStr | None = None
    elastic_api_key: SecretStr | None = None
    site_name: str = 'Assistant'
    public_url: str
    oidc_issuer: str | None = None
    oidc_ca_file: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_admin_group: str = ''
    org_id: str = 'default'
    jarvis_record_retention_days: int = Field(default=90, gt=0)
    producers: list[Producer] = []
    librechat_url: str | None = None
    connectors_enabled: list[Literal['slack', 'jabber', 'mattermost', 'teams', 'telegram', 'email']] = Field(default_factory=list)
    connector_credential_keys: dict[str, SecretStr] = {}
    personal_send_urls: dict[str, str] = Field(default_factory=lambda: {
        platform: f'http://{platform}:8091'
        for platform in ('slack', 'mattermost', 'email', 'teams', 'jabber', 'telegram')})
    librechat_internal_url: str | None = None
    jibre_url: str | None = None
    jabber_url: str | None = None
    teams_url: str | None = None
    telegram_url: str | None = None
    jarvis_mock_mattermost: bool = False
    onboarding_interval: int = Field(default=60, ge=10, le=3600)
    librechat_mongo_url: SecretStr | None = None
    librechat_endpoint: str | None = None
    librechat_model: str | None = None
    jarvis_code_execution_mode: Literal['disabled', 'nsjail', 'microvm'] = 'disabled'
    skill_clients: dict[str, Machine] = {}
    litellm_url: str | None = None
    litellm_master_key: SecretStr | None = None
    missing_key_message: str = 'Add your personal LiteLLM key in Settings, then retry.'
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator('site_name')
    @classmethod
    def validate_site_name(cls, value):
        name = value.strip()
        if not name or not value.isprintable() or len('Re: Welcome to ' + name) > 998:
            raise ValueError('Expected a printable site name suitable for email subjects')
        return name

    @field_validator('personal_send_urls')
    @classmethod
    def personal_origins(cls, urls):
        return {platform: internal_origin(url) for platform, url in urls.items()}

    @field_validator('jarvis_s3_endpoint', 'jarvis_s3_sts_endpoint', 'jibre_url', 'jabber_url', 'teams_url', 'telegram_url',
                     'librechat_internal_url')
    @classmethod
    def internal_service(cls, url):
        if not url:
            return None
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
                raise ValueError('Local chat must use PUBLIC_URL followed by /chat')
            return url
        return http_url(url)

    @property
    def local_chat_origin(self):
        return (self.jarvis_local_http and self.public_url.startswith('http://')
                and self.librechat_url == self.public_url + '/chat')

    @field_validator('oidc_issuer')
    @classmethod
    def validate_url(cls, url):
        return http_url(url) if url else url


try:
    cfg = Settings()
except Exception:
    raise SystemExit('Invalid backend environment settings. See be/README.md.') from None
cipher = Fernet(cfg.encryption_key.get_secret_value().encode())
mongo = MongoClient(cfg.mongo_url.get_secret_value(), tz_aware=True, connect=False,
                    serverSelectionTimeoutMS=8000)
db = cast(JarvisDatabase, mongo.get_database('jarvis', write_concern=WriteConcern('majority')))


def now():
    return datetime.now(timezone.utc)


encrypt = partial(encode, cipher)
decrypt = partial(decode, cipher)


def count(name, session=None, *, amount=1):
    db.analytics.update_one({'_id': cfg.org_id}, {'$inc': {name: amount}},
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
