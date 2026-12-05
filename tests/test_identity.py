"""Exercise the real Registry and SQLite with a mocked HTTPS Identity issuer."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import logging
import secrets
import sqlite3
import threading
from urllib.parse import parse_qs, unquote_plus

import httpx
import pytest
from fastapi.testclient import TestClient

from companion import cli
from registry.config import Settings
from registry.identity_client import IdentityClient, RESOURCE, SCOPE
from registry.main import create_app
from test_registry import card
from test_companion import serve


class Issuer:
    def __init__(self):
        self.requests = []
        self.secret = secrets.token_urlsafe()
        self.jwt = secrets.token_urlsafe()
        self.token_lifetime = 90
        self.token_status = 200
        self.failure = None

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == '/oauth/token':
            return httpx.Response(self.token_status, json=dict(token_type='Bearer', access_token=self.jwt,
                                  expires_in=self.token_lifetime, scope=SCOPE))
        assert request.url.path == '/clients'
        agent_id = json.loads(request.content)['agent_id']
        if self.failure:
            return self.failure(request)
        return httpx.Response(201, json=dict(agent_id=agent_id, client_id=agent_id, client_secret=self.secret,
                                             scopes={'urn:mi4304:staging:broker': ['broker:send']}))

    @property
    def client_requests(self):
        return [r for r in self.requests if r.url.path == '/clients']


@pytest.fixture
def issuer():
    return Issuer()


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url='sqlite:///' + (tmp_path / 'registry.db').as_posix(),
                    join_token=secrets.token_urlsafe(), identity_enabled=True, identity_url='https://identity.test',
                    identity_client_id='reg+istry', identity_client_secret='+' + secrets.token_urlsafe())


def open_app(settings, issuer):
    return TestClient(create_app(settings, identity_transport=httpx.MockTransport(issuer)))


def create(web, settings, card):
    return web.post('/v1/agents', json=card, headers={'X-Registry-Join-Token': settings.join_token})


def test_registration_and_lifecycle(card, settings, issuer, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    with open_app(settings, issuer) as web:
        assert web.post('/v1/agents', json=card).status_code == 403
        assert web.post('/v1/agents', json=card, headers={'Authorization': 'Bearer unknown'}).status_code == 401
        assert issuer.requests == []
        response = create(web, settings, card)
        assert response.status_code == 201 and response.headers['cache-control'] == 'no-store'
        result = response.json()
        assert result['identity_client_secret'] == issuer.secret
        token, provision = issuer.requests
        basic = base64.b64decode(token.headers['Authorization'].split()[1]).decode().split(':')
        assert list(map(unquote_plus, basic)) == [settings.identity_client_id, settings.identity_client_secret]
        assert token.headers['Content-Type'] == 'application/x-www-form-urlencoded'
        assert parse_qs(token.content.decode()) == {'scope': [SCOPE], 'resource': [RESOURCE],
                                                    'grant_type': ['client_credentials']}
        assert json.loads(provision.content) == {'agent_id': card['agent_id']}
        assert provision.headers['Authorization'] == 'Bearer ' + issuer.jwt
        assert provision.headers['Content-Type'] == 'application/json'
        auth = {'Authorization': 'Bearer ' + result['credential']}
        path = '/v1/agents/' + card['agent_id']
        assert create(web, settings, card).status_code == 401
        for reply in (web.get('/v1/agents'), web.get(path), web.get(path+'/status'),
                      web.post(path+'/heartbeat', headers=auth), web.patch(path, json={'name': 'updated'}, headers=auth),
                      web.post(path+'/unregister', headers=auth), web.post('/v1/agents', json=card, headers=auth)):
            assert reply.status_code == 200
            assert 'identity_client_secret' not in reply.text and issuer.secret not in reply.text
            assert result['credential'] not in reply.text
        assert web.delete(path, headers=auth).status_code == 204
        assert len(issuer.requests) == 2
    for value in (issuer.secret, issuer.jwt, settings.identity_client_secret, result['credential'], settings.join_token):
        assert value not in caplog.text and value.encode() not in (tmp_path / 'registry.db').read_bytes()


def test_cache_respects_expiry_margin(settings, issuer):
    now = [10.]
    client = IdentityClient(settings, transport=httpx.MockTransport(issuer), clock=lambda: now[0])
    try:
        client.provision('one')
        now[0] += 59
        client.provision('two')
        now[0] += 1
        client.provision('three')
        assert [r.url.path for r in issuer.requests] == ['/oauth/token', '/clients', '/clients', '/oauth/token', '/clients']
    finally:
        client.close()


@pytest.mark.parametrize('agent_id,valid', [('A', True), ('A'+'_-1'*21, True), ('a'*65, False),
                                          ('legacy.id', False), ('_first', False), ('', False)])
def test_id_boundary(card, settings, issuer, agent_id, valid):
    with open_app(settings, issuer) as web:
        response = create(web, settings, card | {'agent_id': agent_id})
        assert response.status_code == (201 if valid else 422)
        assert bool(issuer.client_requests) == valid


def test_legacy_existing_agent(card, settings, issuer):
    card = card | {'agent_id': 'legacy.' + 'a'*65}
    with open_app(replace(settings, identity_enabled=False), issuer) as web:
        initial = create(web, settings, card).json()
        assert 'identity_client_secret' not in initial
    with open_app(settings, issuer) as web:
        auth = {'Authorization': 'Bearer ' + initial['credential']}
        assert web.post('/v1/agents', json=card, headers=auth).status_code == 200
        assert web.post('/v1/agents/'+card['agent_id']+'/heartbeat', headers=auth).status_code == 200
    assert not issuer.requests


def test_companion_uses_only_ownership_after_identity_creation(card, settings, issuer):
    with open_app(settings, issuer) as web:
        record = create(web, settings, card).json()

        def forward(request):
            body = request.rfile.read(int(request.headers.get('Content-Length', '0')))
            if request.command == 'POST':
                assert request.headers['Authorization'] == 'Bearer ' + record['credential']
            reply = web.request(request.command, request.path, headers=dict(request.headers), content=body)
            return reply.status_code, {}, reply.json()

        with serve(forward) as origin:
            cfg = cli.Config(origin, {k: record[k] for k in cli.FIELDS}, record['credential'])
            api = cli.API(cfg, origin + '/health', 2)
            assert api.register(api.lookup()) == settings.heartbeat_seconds
            api.heartbeat()
            api.withdraw()
        assert web.get('/v1/agents/'+card['agent_id']).json()['status'] == 'UNREGISTERED'
        assert len(issuer.client_requests) == 1


@pytest.mark.parametrize('fault,status,hold', [(400,422,False), (401,502,False), (403,502,False),
                          (409,409,True), (500,503,True), (503,503,True), (307,502,True),
                          ('timeout',503,True), ('bad-json',502,True), ('bad-id',502,True),
                          ('missing-secret',502,True), ('wrong-client',502,True)])
def test_provision_failure_and_retry_policy(card, settings, issuer, fault, status, hold):
    def fail(request):
        if fault == 'timeout':
            raise httpx.ReadTimeout('upstream diagnostic ' + issuer.secret)
        if fault == 'bad-json':
            return httpx.Response(201, content=b'{')
        if isinstance(fault, str):
            data = dict(agent_id=card['agent_id'], client_id=card['agent_id'], client_secret=issuer.secret,
                        scopes={'broker':['send']})
            if fault == 'bad-id':
                data['agent_id'] = 'wrong'
            elif fault == 'wrong-client':
                data['client_id'] = 'wrong'
            else:
                del data['client_secret']
            return httpx.Response(201, json=data)
        return httpx.Response(fault, text=issuer.secret)
    issuer.failure = fail
    with open_app(settings, issuer) as web:
        reply = create(web, settings, card)
        assert reply.status_code == status and issuer.secret not in reply.text
        assert web.get('/v1/agents?active_only=false').json() == []
        assert web.get('/v1/agents/'+card['agent_id']).status_code == 404
    issuer.failure = None
    with open_app(settings, issuer) as restarted:
        assert create(restarted, settings, card).status_code == (409 if hold else 201)
        assert len(issuer.client_requests) == (1 if hold else 2)
    if hold:
        with open_app(replace(settings, identity_enabled=False), issuer) as disabled:
            assert create(disabled, settings, card).status_code == 409


@pytest.mark.parametrize('status', [400, 401, 403, 503])
def test_token_failure_is_safe_to_retry(card, settings, issuer, status):
    issuer.token_status = status
    with open_app(settings, issuer) as web:
        assert create(web, settings, card).status_code == (503 if status == 503 else 502)
        assert not issuer.client_requests
        issuer.token_status = 200
        assert create(web, settings, card).status_code == 201


def test_commit_failure_after_remote_success(card, settings, issuer, tmp_path):
    with open_app(settings, issuer) as web:
        with sqlite3.connect(tmp_path / 'registry.db') as db:
            db.execute("CREATE TRIGGER inject BEFORE INSERT ON agents BEGIN SELECT RAISE(ABORT,'test'); END")
        reply = create(web, settings, card)
        assert reply.status_code == 503 and 'reconciliation' in reply.text
        assert issuer.secret not in reply.text
    with open_app(settings, issuer) as web:
        assert create(web, settings, card).status_code == 409
        assert len(issuer.client_requests) == 1 and web.get('/v1/agents?active_only=false').json() == []


@pytest.mark.parametrize('fault', ['timeout', 'invalid-json', 'missing-token', 'unsafe-token', 'bad-ttl'])
def test_invalid_token_exchange_never_dispatches_clients(card, settings, issuer, fault):
    def fail_token(request):
        assert request.url.path == '/oauth/token'
        if fault == 'timeout':
            raise httpx.ConnectTimeout('network diagnostic')
        if fault == 'invalid-json':
            return httpx.Response(200, content=b'{')
        data = dict(token_type='Bearer', access_token='valid', expires_in=90)
        if fault == 'missing-token':
            del data['access_token']
        elif fault == 'bad-ttl':
            data['expires_in'] = False
        else:
            data['access_token'] = 'bad token'
        return httpx.Response(200, json=data)
    with open_app(settings, fail_token) as web:
        assert create(web, settings, card).status_code == (503 if fault == 'timeout' else 502)
    with open_app(settings, issuer) as web:
        assert create(web, settings, card).status_code == 201


def test_401_discards_cached_token_without_replaying_clients(card, settings, issuer):
    with open_app(settings, issuer) as web:
        issuer.failure = lambda request: httpx.Response(401)
        assert create(web, settings, card).status_code == 502
        issuer.failure = None
        assert create(web, settings, card).status_code == 201
    assert [r.url.path for r in issuer.requests] == ['/oauth/token', '/clients', '/oauth/token', '/clients']


def test_concurrent_registration_and_unrelated_writer(card, settings, issuer):
    entered, release = threading.Event(), threading.Event()
    def pause(request):
        issuer.failure = None
        entered.set()
        assert release.wait(6)
        return httpx.Response(201, json=dict(agent_id=card['agent_id'], client_id=card['agent_id'],
                             client_secret=issuer.secret, scopes={'broker':['send']}))
    with open_app(settings, issuer) as web, ThreadPoolExecutor() as pool:
        issuer.failure = pause
        pending = pool.submit(create, web, settings, card)
        try:
            assert entered.wait(3)
            assert create(web, settings, card).status_code == 409
            assert create(web, settings, card | {'agent_id':'independent'}).status_code == 201
        finally:
            release.set()
        assert pending.result(timeout=5).status_code == 201
        assert len(issuer.client_requests) == 2


@pytest.mark.parametrize('changes', [dict(identity_url='http://identity.test'), dict(identity_url=''),
                         dict(identity_url='https://user:password@identity.test'), dict(identity_url='https://host/path'),
                         dict(identity_client_id=''), dict(identity_client_secret=' '),
                         dict(allow_open_registration=True, join_token=None)])
def test_enabled_configuration_fails_closed(settings, changes):
    with pytest.raises(ValueError):
        replace(settings, **changes)
