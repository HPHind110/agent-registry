import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


def validate_identity(url_value, client_id, secret):
    try:
        url = urlsplit(url_value)
        valid = (url.scheme == 'https' and url.hostname and url.username is None
                 and url.path in ('', '/') and not url.query and not url.fragment
                 and not any(c.isspace() or c in '\\?#' for c in url_value)
                 and url.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('IDENTITY_URL must be an HTTPS origin')
    if not client_id.strip() or not secret.strip():
        raise ValueError('Identity provisioning requires Registry Identity client ID and secret')


@dataclass(frozen=True)
class Settings:
    database_url: str = 'sqlite:///./registry.db'
    ttl_seconds: int = 30
    heartbeat_seconds: int = 10
    suspect_seconds: float | None = None

    join_token: str | None = field(default=None, repr=False)
    allow_open_registration: bool = False
    identity_enabled: bool = False
    identity_url: str = ''
    identity_client_id: str = ''
    identity_client_secret: str = field(default='', repr=False)

    def __post_init__(self):
        if self.identity_enabled:
            validate_identity(self.identity_url, self.identity_client_id, self.identity_client_secret)
            if not self.join_token or not self.join_token.strip():
                raise ValueError('REGISTRY_JOIN_TOKEN is required when Identity provisioning is enabled')
        if not 0 < self.heartbeat_seconds < self.ttl_seconds:
            raise ValueError('Require 0 < heartbeat_seconds < ttl_seconds')
        if self.suspect_seconds is None:
            object.__setattr__(self, 'suspect_seconds', (self.heartbeat_seconds + self.ttl_seconds) / 2)
        if not self.heartbeat_seconds < self.suspect_seconds < self.ttl_seconds:
            raise ValueError('Require heartbeat < suspect < TTL')

    @classmethod
    def from_env(cls):
        enabled = os.getenv('REGISTRY_IDENTITY_PROVISIONING', '0')
        if enabled not in {'0', '1'}:
            raise ValueError('REGISTRY_IDENTITY_PROVISIONING must be 0 or 1')
        return cls(
            identity_enabled=enabled == '1',
            identity_url=os.getenv('IDENTITY_URL', ''),
            identity_client_id=os.getenv('REGISTRY_IDENTITY_CLIENT_ID', ''),
            identity_client_secret=os.getenv('REGISTRY_IDENTITY_CLIENT_SECRET', ''),
            join_token=os.environ.get('REGISTRY_JOIN_TOKEN'),
            allow_open_registration=os.getenv('REGISTRY_ALLOW_OPEN_REGISTRATION') == '1',
            database_url=os.getenv('REGISTRY_DATABASE_URL', 'sqlite:///./registry.db'),
            ttl_seconds=int(os.getenv('REGISTRY_TTL_SECONDS', '30')),
            heartbeat_seconds=int(os.getenv('REGISTRY_HEARTBEAT_SECONDS', '10')),
            suspect_seconds=float(os.environ['REGISTRY_SUSPECT_SECONDS']) if 'REGISTRY_SUSPECT_SECONDS' in os.environ else None,
        )
