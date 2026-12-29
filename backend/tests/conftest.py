"""
Tests only ever use a throwaway data folder, never the user's own.

This runs before any test imports the app. backend/.env can also set RUPEETRAIL_DATA_DIR, and
the app lets it win over the environment, so the folder actually chosen is checked too: if it
isn't the throwaway one, nothing runs.
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

_THROWAWAY = Path(tempfile.mkdtemp(prefix="rupeetrail-tests-")).resolve()
os.environ["RUPEETRAIL_DATA_DIR"] = str(_THROWAWAY)

from app import storage  # noqa: E402  (only works out the path; opens no data)

if storage.DATA_DIR != _THROWAWAY:
    pytest.exit(
        "Tests stopped: backend/.env points RUPEETRAIL_DATA_DIR at another folder. "
        "Remove that line before running the tests.",
        returncode=1,
    )


def pytest_unconfigure(config):
    shutil.rmtree(_THROWAWAY, ignore_errors=True)
