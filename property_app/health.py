"""Health payload shared by both deployed apps (#80).

`version` comes from the installed package metadata; `git_sha` from the
`GIT_SHA` environment variable, which each Dockerfile sets from a build
argument the release workflow passes (scripts/deploy_fly.py). A local or
manual build without it reports `git_sha: null` rather than a guess.
"""
from __future__ import annotations

import os
import re
from importlib.metadata import PackageNotFoundError, version

_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def _version() -> str | None:
    try:
        return version("property-shared")
    except PackageNotFoundError:
        return None


def _git_sha() -> str | None:
    sha = (os.environ.get("GIT_SHA") or "").strip().lower()
    return sha if _SHA.fullmatch(sha) else None


def health_payload() -> dict[str, str | None]:
    return {"status": "ok", "version": _version(), "git_sha": _git_sha()}
