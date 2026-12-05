"""Local operator commands against disposable databases and a mock Identity issuer."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
import logging
import os
import sqlite3
import stat
import subprocess
import sys
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from registry import admin
from registry.config import Settings
from registry.identity_client import IdentityClient, RESOURCE, SCOPE
from registry.main import create_app
from test_identity import Issuer
from test_registry import card, register


RESET = 'reset_ownership'
PROVISION = 'provision_identity'


@pytest.fixture
def case(tmp_path, card, monkeypatch):
    db = tmp_path / 'registry.db'
    key = tmp_path / 'protected-output'
    settings = Settings(database_url='sqlite:///' + db.as_posix(), allow_open_registration=True)
    issuer = Issuer()
    with TestClient(create_app(settings)) as web:
        record, auth = register(web, card)
        register(web, card | {'agent_id':'unrelated'})
        monkeypatch.setattr('builtins.input', lambda _: card['agent_id'])
        yield SimpleNamespace(db=db, key=key, web=web, card=card, agent=card['agent_id'],
                              owner=record['credential'], auth=auth, issuer=issuer, settings=settings)


def cli(c, action, *, dry=False, agent=None, output=None):
    args = ['--database', str(c.db), '--agent-id', agent or c.agent]
    args += ['--dry-run'] if dry else ['--apply', '--secret-file', str(output or c.key)]
    return admin.run(action, args)


def rows(c, table='agents'):
    with closing(sqlite3.connect(c.db)) as db:
        return db.execute('SELECT * FROM ' + table + ' ORDER BY agent_id').fetchall()


def mocked_identity(c, monkeypatch):
    settings = replace(c.settings, identity_url='https://issuer.test', identity_client_id='registry',
                       identity_client_secret='test-service')
    monkeypatch.setattr(admin, 'identity_client', lambda: IdentityClient(settings, transport=httpx.MockTransport(c.issuer)))


@pytest.mark.parametrize('action', [RESET, PROVISION])
def test_dry_run_and_missing_targets(case, action, monkeypatch, capsys):
    c = case
    before = c.db.read_bytes()
    monkeypatch.setattr(admin, 'identity_client', lambda: pytest.fail('unexpected HTTP client'))
    assert cli(c, action, dry=True) == 0
    if action == PROVISION:
        assert 'unknown' in capsys.readouterr().out
    assert cli(c, action, agent='missing') == 2
    missing = c.db.with_name('missing.db')
    assert admin.run(action, ['--database',str(missing),'--agent-id',c.agent,'--dry-run']) == 2
    assert not missing.exists() and not c.key.exists() and c.db.read_bytes() == before


@pytest.mark.parametrize('answer', ['wrong', None])
@pytest.mark.parametrize('action', [RESET, PROVISION])
def test_must_confirm_exact_id(case, action, answer, monkeypatch):
    def confirm(_):
        if answer is None:
            raise EOFError
        return answer
    monkeypatch.setattr('builtins.input', confirm)
    before = rows(case)
    assert cli(case, action) == 2
    assert before == rows(case) and not case.key.exists()


@pytest.mark.parametrize('action', [RESET, PROVISION])
def test_output_collision(case, action, monkeypatch):
    mocked_identity(case, monkeypatch)
    case.key.write_text('sentinel')
    before = rows(case)
    assert cli(case, action) == 2
    assert case.key.read_text() == 'sentinel' and not case.issuer.requests
    assert before == rows(case) and not rows(case, 'identity_reservations')


def test_reset_ownership(case, monkeypatch, capsys, caplog):
    c = case
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(admin, 'identity_client', lambda: pytest.fail('reset contacted Identity'))
    path = '/v1/agents/' + c.agent
    before = c.web.get(path).json()
    other = rows(c)[0]
    assert cli(c, RESET) == 0
    new = c.key.read_text()
    if os.name != 'nt':
        assert stat.S_IMODE(c.key.stat().st_mode) == 0o600
    after = c.web.get(path).json()
    assert after['status'] == 'UNREGISTERED'
    assert all(after[k] == v for k,v in before.items() if k not in {'lease_expires_at','updated_at','status'})
    assert not any(a['agent_id'] == c.agent for a in c.web.get('/v1/agents').json())
    assert c.web.post(path+'/heartbeat', headers=c.auth).status_code == 401
    assert c.web.post('/v1/agents', json=c.card, headers=c.auth).status_code == 401
    auth = {'Authorization': 'Bearer '+new}
    assert c.web.post(path+'/heartbeat', headers=auth).status_code == 409
    assert c.web.post('/v1/agents', json=c.card, headers=auth).status_code == 200
    assert c.web.post(path+'/heartbeat', headers=auth).status_code == 200
    assert rows(c)[0] == other
    output = ''.join(capsys.readouterr()) + caplog.text
    for secret in [c.owner, new, admin.digest(new), admin.digest(c.owner)]:
        assert secret not in output


def test_owner_file_write_failure(case, monkeypatch):
    before = rows(case)
    def fail(*_):
        raise OSError
    monkeypatch.setattr(admin, 'save_secret', fail)
    assert cli(case, RESET) == 2
    assert rows(case) == before


@pytest.mark.parametrize('committed', [False, True])
def test_uncertain_ownership_commit_keeps_material(case, monkeypatch, committed):
    original_connect = admin.connect
    class Uncertain(sqlite3.Connection):
        def commit(self):
            if committed:
                super().commit()
            raise sqlite3.OperationalError('lost commit acknowledgement')
    def connect(path, mode):
        if mode == 'ro':
            return original_connect(path, mode)
        return sqlite3.connect(path, isolation_level=None, factory=Uncertain)
    monkeypatch.setattr(admin, 'connect', connect)
    assert cli(case, RESET) == 3
    auth = {'Authorization':'Bearer '+case.key.read_text()}
    assert case.web.post('/v1/agents', json=case.card, headers=auth).status_code == (200 if committed else 401)


def test_legacy_provision(case, monkeypatch, capsys, caplog):
    c = case
    mocked_identity(c, monkeypatch)
    caplog.set_level(logging.DEBUG)
    before = rows(c)
    assert cli(c, PROVISION, agent='legacy.id') == 2
    assert not c.issuer.requests
    assert cli(c, PROVISION) == 0
    assert c.key.read_text() == c.issuer.secret and rows(c) == before
    assert not rows(c, 'identity_reservations')
    token, client = c.issuer.requests
    assert token.url.path == '/oauth/token'
    assert parse_qs(token.content.decode()) == {'grant_type':['client_credentials'],'resource':[RESOURCE],'scope':[SCOPE]}
    assert client.url.path == '/clients' and json.loads(client.content) == {'agent_id':c.agent}
    assert client.headers['Authorization'] == 'Bearer '+c.issuer.jwt
    output = ''.join(capsys.readouterr()) + caplog.text
    for value in [c.owner, c.issuer.secret, c.issuer.jwt, 'test-service', token.headers['Authorization']]:
        assert value not in output and value.encode() not in c.db.read_bytes()


@pytest.mark.parametrize('fault', [409, 503, 'timeout', 'invalid', 'disk'])
def test_provision_uncertainty_blocks_retry(case, monkeypatch, capsys, fault):
    c = case
    mocked_identity(c, monkeypatch)
    before = rows(c)
    def fail(_):
        if fault == 'timeout':
            raise httpx.ReadTimeout(c.issuer.secret)
        return httpx.Response(201 if fault == 'invalid' else fault, text=c.issuer.secret)
    if fault == 'disk':
        def disk(*_):
            raise OSError(c.issuer.secret)
        monkeypatch.setattr(admin, 'save_secret', disk)
    else:
        c.issuer.failure = fail
    assert cli(c, PROVISION) == 3
    assert cli(c, PROVISION, output=c.key.with_suffix('.second')) == 3
    assert len(c.issuer.client_requests) == 1
    assert rows(c,'identity_reservations')[0][1].startswith('adm-') and rows(c) == before
    assert c.issuer.secret not in ''.join(capsys.readouterr())


def test_token_failure_releases_unused_reservation(case, monkeypatch):
    c = case
    mocked_identity(c, monkeypatch)
    c.issuer.token_status = 401
    assert cli(c, PROVISION) == 2 and not c.issuer.client_requests
    assert not rows(c,'identity_reservations')
    c.issuer.token_status = 200
    assert cli(c, PROVISION, output=c.key.with_suffix('.new')) == 0


def test_failed_update_rolls_back_ownership(case):
    before = rows(case)
    with closing(sqlite3.connect(case.db)) as db:
        db.execute("CREATE TRIGGER fail_update BEFORE UPDATE ON agents BEGIN SELECT RAISE(ABORT, 'failed'); END")
    assert cli(case, RESET) == 2
    assert rows(case) == before
    assert case.key.stat().st_size > 0


def test_finalization_failure_keeps_secret_and_blocks_second_post(case, monkeypatch):
    mocked_identity(case, monkeypatch)
    with closing(sqlite3.connect(case.db)) as db:
        db.execute("CREATE TRIGGER fail_clear BEFORE DELETE ON identity_reservations BEGIN SELECT RAISE(ABORT, 'failed'); END")
    assert cli(case, PROVISION) == 3
    assert case.key.read_text() == case.issuer.secret
    assert rows(case, 'identity_reservations')
    assert cli(case, PROVISION, output=case.key.with_suffix('.new')) == 3
    assert len(case.issuer.client_requests) == 1


def test_reject_output_in_git_checkout(case):
    checkout = case.key.parent / 'checkout'
    checkout.mkdir()
    (checkout / '.git').mkdir()
    before = rows(case)
    assert cli(case, RESET, output=checkout / 'handoff') == 2
    assert rows(case) == before and not (checkout / 'handoff').exists()


def test_admin_identity_settings_independent_of_join_token(monkeypatch):
    monkeypatch.delenv('REGISTRY_JOIN_TOKEN', raising=False)
    monkeypatch.setenv('IDENTITY_URL', 'https://issuer.test')
    monkeypatch.setenv('REGISTRY_IDENTITY_CLIENT_ID', 'registry')
    monkeypatch.setenv('REGISTRY_IDENTITY_CLIENT_SECRET', 'mock-service')
    with closing(admin.identity_client()) as client:
        assert client.http.base_url.host == 'issuer.test'
    monkeypatch.setenv('IDENTITY_URL', 'http://issuer.test')
    with pytest.raises(ValueError):
        admin.identity_client()


def test_reservation_during_http_allows_sqlite_writer(case, monkeypatch):
    c = case
    mocked_identity(c, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    def pause(request):
        entered.set()
        assert release.wait(8)
        return httpx.Response(201, json=dict(agent_id=c.agent,client_id=c.agent,client_secret=c.issuer.secret,
                                             scopes={'broker':['broker:send']}))
    c.issuer.failure = pause
    with ThreadPoolExecutor() as pool:
        work = pool.submit(cli, c, PROVISION)
        try:
            assert entered.wait(4)
            assert cli(c, PROVISION, output=c.key.with_suffix('.other')) == 3
            with closing(sqlite3.connect(c.db, timeout=0)) as db:
                db.execute('BEGIN IMMEDIATE')
        finally:
            release.set()
        assert work.result() == 0
    assert len(c.issuer.client_requests) == 1 and not rows(c,'identity_reservations')


@pytest.mark.parametrize('action', [RESET, PROVISION])
def test_module_entrypoints(action, case):
    result = subprocess.run([sys.executable,'-m','scripts.'+action,'--database',str(case.db),
                             '--agent-id',case.agent,'--dry-run'], capture_output=True, timeout=15)
    assert result.returncode == 0 and not result.stderr
