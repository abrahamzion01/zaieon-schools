"""WSGI entry point for production servers such as gunicorn.

Run from the repository root:

    gunicorn --workers 2 --threads 4 --bind 0.0.0.0:8000 wsgi:application
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "student-result-system"))

from web.app import app  # noqa: E402  (path setup must run first)

application = app
