"""Pytest configuration for the ZAIEON Schools package.

Adding this file makes the project root importable regardless of the
directory pytest is launched from, so ``database``, ``authentication``,
``main`` and the ``web`` package resolve reliably.
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Give the Flask app a stable signing key during tests so the missing
# SECRET_KEY warning does not fire and sessions behave deterministically.
os.environ.setdefault("SECRET_KEY", "test-secret-key")
