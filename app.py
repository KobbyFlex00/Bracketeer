"""Vercel entrypoint: its Flask preset loads the top-level `app` from this file."""
from bracketeer import create_app

app = create_app()
