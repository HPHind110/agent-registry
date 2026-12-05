"""Local operator commands. Runtime credentials are never returned to the terminal."""
import argparse
from contextlib import closing
import getpass
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from uuid import uuid4
import warnings

from .config import Settings, validate_identity
from .identity_client import AGENT_ID, IdentityClient, IdentityError
from .leases import utc_now
from .secret_file import open_secret, save_secret
from .service import digest


class AdminError(Exception):
    """Safe to display to an operator."""


class Reconcile(AdminError):
    """A durable write or remote action needs inspection before another attempt."""


def connect(database, mode):
    db = sqlite3.connect(database.as_uri() + '?mode=' + mode, uri=True, isolation_level=None, timeout=5)
    if mode == 'rw':
        db.execute('PRAGMA synchronous=FULL')
    return db


def timestamp():
    return utc_now().replace(tzinfo=None).isoformat(sep=' ', timespec='microseconds')


def inspect_agent(db, agent_id, identity):
    row = db.execute('SELECT registered_at, credential_hash FROM agents WHERE agent_id=?', (agent_id,)).fetchone()
    if row is None:
        raise AdminError('Agent does not exist in the selected database.')
    if identity and db.execute('SELECT 1 FROM identity_reservations WHERE agent_id=?', (agent_id,)).fetchone():
        raise Reconcile('Existing Identity reservation. Reconcile with the Identity administrator.')
    return row


def commit(db):
    # Keep files/reservations on an uncertain COMMIT, including loss of its acknowledgement.
    try:
        db.commit()
    except (sqlite3.Error, KeyboardInterrupt):
        raise Reconcile('Commit outcome uncertain. Preserve the output file and inspect the database before retrying.') from None


def reset(db, database, agent_id, output, approved):
    db.execute('BEGIN IMMEDIATE')
    if inspect_agent(db, agent_id, False) != approved:
        raise AdminError('Agent ownership changed since confirmation. Verify the requester again.')
    new_key = secrets.token_urlsafe(32)
    with open_secret(output, database) as out:
        save_secret(out, output, new_key)
    now = timestamp()
    db.execute('UPDATE agents SET credential_hash=?, withdrawn=1, lease_expires_at=?, updated_at=? WHERE agent_id=?',
               (digest(new_key), now, now, agent_id))
    commit(db)


def clear_reservation(db, agent_id, attempt):
    removed = db.execute('DELETE FROM identity_reservations WHERE agent_id=? AND attempt=?', (agent_id, attempt))
    if removed.rowcount != 1:
        raise Reconcile('Reservation changed. Preserve any output and reconcile with the Identity administrator.')
    commit(db)


def identity_client():
    secret = os.getenv('REGISTRY_IDENTITY_CLIENT_SECRET', '')
    if not secret and sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            try:
                secret = getpass.getpass('Registry Identity service secret: ')
            except getpass.GetPassWarning:
                raise AdminError('A masked terminal or secure service environment is required.') from None
    settings = Settings(identity_url=os.getenv('IDENTITY_URL', ''),
                        identity_client_id=os.getenv('REGISTRY_IDENTITY_CLIENT_ID', ''),
                        identity_client_secret=secret)
    validate_identity(settings.identity_url, settings.identity_client_id, settings.identity_client_secret)
    return IdentityClient(settings)


def provision(db, database, agent_id, output, approved):
    with closing(identity_client()) as client:
        db.execute('BEGIN IMMEDIATE')
        if inspect_agent(db, agent_id, True) != approved:
            raise AdminError('Agent ownership changed since confirmation. Verify the requester again.')
        attempt = 'adm-' + uuid4().hex[:28]
        # Create an empty exclusive destination before consuming a one-time secret.
        with open_secret(output, database) as out:
            db.execute('INSERT INTO identity_reservations(agent_id, attempt, started_at) VALUES(?,?,?)',
                       (agent_id, attempt, timestamp()))
            commit(db)
            try:
                secret = client.provision(agent_id)
            except IdentityError as exc:
                if exc.hold:
                    raise Reconcile(str(exc)) from None
                try:
                    db.execute('BEGIN IMMEDIATE')
                    clear_reservation(db, agent_id, attempt)
                except sqlite3.Error:
                    raise Reconcile('Unable to confirm reservation cleanup. Inspect the database before retrying.') from None
                raise AdminError(str(exc)) from None
            except (Exception, KeyboardInterrupt):
                raise Reconcile('Identity outcome unknown. Preserve the reservation and contact Identity.') from None
            try:
                save_secret(out, output, secret)
                out.close()
            except (OSError, ValueError, KeyboardInterrupt):
                raise Reconcile('Identity issued a secret but durable output failed. Preserve the file and reservation; contact Identity.') from None
        # If the process stops before this commit the reservation survives.
        try:
            db.execute('BEGIN IMMEDIATE')
            if inspect_agent(db, agent_id, False) != approved:
                raise AdminError('Ownership changed')
            clear_reservation(db, agent_id, attempt)
        except (AdminError, sqlite3.Error):
            raise Reconcile('Identity issued a secret. Keep the file private and reconcile the reservation before delivery.') from None


def run(operation, argv=None):
    identity = operation == 'provision_identity'
    parser = argparse.ArgumentParser(prog='python -m scripts.' + operation)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--agent-id', required=True)
    parser.add_argument('--secret-file', type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--dry-run', action='store_true')
    modes.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if args.apply and args.secret_file is None:
        parser.error('--apply requires --secret-file')
    try:
        pattern = AGENT_ID if identity else re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')
        if not pattern.fullmatch(args.agent_id):
            raise AdminError('Agent ID is invalid for this operation.')
        database = args.database.resolve(strict=True)
        if not database.is_file():
            raise AdminError('Select an existing SQLite database file.')
        with closing(connect(database, 'ro')) as db:
            approved = inspect_agent(db, args.agent_id, identity)
        print(f'{operation} | database={database} | agent_id={args.agent_id}')
        if args.dry_run:
            print('Local check passed.' + (' Remote Identity account existence is unknown.' if identity else ''))
            return 0
        if input('After out-of-band ownership verification, type the exact Agent ID: ') != args.agent_id:
            raise AdminError('Confirmation did not match. Operation cancelled.')
        with closing(connect(database, 'rw')) as db:
            action = provision if identity else reset
            action(db, database, args.agent_id, args.secret_file, approved)
        print('Completed. Deliver the protected output file through the approved private channel.')
        return 0
    except Reconcile as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except AdminError as exc:
        print(str(exc), file=sys.stderr)
    except (KeyboardInterrupt, EOFError):
        print('Interrupted. Check any existing file and reservation before retrying.', file=sys.stderr)
    except (OSError, ValueError, sqlite3.Error):
        print('Check the existing database, schema, Identity configuration and private output path. '
              'Keep any file already created and inspect operation state before retrying.', file=sys.stderr)
    return 2
