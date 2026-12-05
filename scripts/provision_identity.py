"""Provision an Identity client for a verified existing Agent."""
from registry.admin import run


if __name__ == '__main__':
    raise SystemExit(run('provision_identity'))
