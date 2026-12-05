"""Replace a lost Registry ownership credential after operator verification."""
from registry.admin import run


if __name__ == '__main__':
    raise SystemExit(run('reset_ownership'))
