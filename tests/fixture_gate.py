"""Skip gates for heavy local fixtures that are not distributed with the repo."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def require(*relative: str) -> Path:
    """Return a repository fixture path, or skip the running test."""
    path = ROOT.joinpath(*relative)
    if not path.exists():
        pytest.skip(f'local fixture unavailable: {path}')
    return path


def missing(*relative: str) -> bool:
    """True when a repository fixture is not installed."""
    return not ROOT.joinpath(*relative).exists()
