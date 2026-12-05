"""Registry service credentials are used only with this configured HTTPS origin."""
import re
import threading
import time
from urllib.parse import quote_plus

import httpx


RESOURCE = 'urn:mi4304:staging:identity'
SCOPE = 'identity:provision'
AGENT_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
RECONCILE = 'Contact the Registry operator for reconciliation before retrying.'


class IdentityError(Exception):
    def __init__(self, code, detail, *, hold=False):
        super().__init__(detail)
        self.code = code
        self.hold = hold


class IdentityClient:
    def __init__(self, settings, *, transport=None, clock=time.monotonic):
        self.http = httpx.Client(base_url=settings.identity_url, timeout=4.0, trust_env=False,
                                 follow_redirects=False, transport=transport)
        # The issuer decodes each Basic component using unquote_plus.
        self.auth = httpx.BasicAuth(quote_plus(settings.identity_client_id),
                                    quote_plus(settings.identity_client_secret))
        self.clock = clock
        self._lock = threading.Lock()
        self._token = None
        self._refresh_at = 0

    def close(self):
        self.http.close()

    def access_token(self):
        with self._lock:
            now = self.clock()
            if self._token and now < self._refresh_at:
                return self._token
            try:
                response = self.http.post('/oauth/token', auth=self.auth, data={
                    'grant_type': 'client_credentials', 'resource': RESOURCE, 'scope': SCOPE})
            except httpx.RequestError:
                raise IdentityError(503, 'Identity token service unavailable. No client request was sent.') from None
            if response.status_code != 200:
                if response.status_code >= 500 or response.status_code in {408, 429}:
                    raise IdentityError(503, 'Identity token service temporarily unavailable.')
                raise IdentityError(502, 'Identity rejected the Registry token request. Check service credentials and grant.')
            try:
                data = response.json()
                token = data['access_token']
                lifetime = data['expires_in']
                if (data['token_type'].lower() != 'bearer' or data.get('scope', SCOPE) != SCOPE
                        or not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token)
                        or type(lifetime) is not int or not 0 < lifetime <= 2**31):
                    raise ValueError
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                raise IdentityError(502, 'Identity returned an invalid token response.') from None
            self._token, self._refresh_at = token, now + lifetime - 30
            return token

    def provision(self, agent_id):
        token = self.access_token()
        try:
            response = self.http.post('/clients', json={'agent_id': agent_id},
                                      headers={'Authorization': 'Bearer ' + token})
        except httpx.RequestError:
            raise IdentityError(503, 'Identity client request outcome unknown. ' + RECONCILE, hold=True) from None
        status = response.status_code
        if status == 400:
            raise IdentityError(422, 'Identity rejected the Agent ID or client request.')
        if status == 401:
            with self._lock:
                if self._token == token:
                    self._token = None
            raise IdentityError(502, 'Identity rejected the Registry service token. Check service configuration.')
        if status == 403:
            raise IdentityError(502, 'Identity denied provisioning. Check the Registry identity:provision grant.')
        if status == 409:
            raise IdentityError(409, 'Identity client already exists. ' + RECONCILE, hold=True)
        if status != 201:
            code = 503 if status >= 500 or status in {408, 429} else 502
            raise IdentityError(code, 'Identity client creation unconfirmed. ' + RECONCILE, hold=True)
        try:
            data = response.json()
            secret = data['client_secret']
            scopes = data['scopes']
            if (data['agent_id'] != agent_id or data['client_id'] != agent_id
                    or not isinstance(secret, str) or not secret.strip()
                    or not isinstance(scopes, dict) or not scopes
                    or not all(resource and isinstance(items, list) and items
                               and all(isinstance(s, str) and s for s in items)
                               for resource, items in scopes.items())):
                raise ValueError
        except (KeyError, TypeError, ValueError, RecursionError):
            raise IdentityError(502, 'Identity returned an invalid creation response. ' + RECONCILE, hold=True) from None
        return secret
