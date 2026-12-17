import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(code: str, **env: str) -> subprocess.CompletedProcess:
    # Config reads the environment at import time, so each case runs in a fresh interpreter.
    base = {k: v for k, v in os.environ.items() if k not in ("VERCEL", "BRACKETEER_ENV", "SECRET_KEY", "DATABASE_URL")}
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**base, **env}, capture_output=True, text=True)


def test_vercel_without_secret_key_refuses_to_start():
    r = _run("from bracketeer import create_app; create_app()", VERCEL="1", DATABASE_URL="sqlite://")
    assert r.returncode != 0
    assert "SECRET_KEY must be set" in r.stderr


def test_vercel_is_production_with_secure_cookies():
    r = _run(
        "from bracketeer.config import Config as C; print(C.PRODUCTION, C.SESSION_COOKIE_SECURE, C.SECRET_KEY)",
        VERCEL="1", SECRET_KEY="k" * 40, DATABASE_URL="sqlite://",
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["True", "True", "k" * 40]
