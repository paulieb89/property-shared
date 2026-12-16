"""/health reports the deployed version and commit (#80)."""
from __future__ import annotations

from importlib.metadata import version

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("raw,expected", [
    ("0123abc", "0123abc"),
    ("ABCDEF1234567890ABCDEF1234567890ABCDEF12", "abcdef1234567890abcdef1234567890abcdef12"),
    ("", None),
    ("not-a-sha", None),
    ("0123abc; rm -rf /", None),
])
def test_git_sha_is_reported_only_when_it_is_a_commit_id(monkeypatch, raw, expected):
    from property_app.health import health_payload

    monkeypatch.setenv("GIT_SHA", raw)
    payload = health_payload()
    assert payload == {"status": "ok", "version": version("property-shared"), "git_sha": expected}


def test_unset_git_sha_is_null(monkeypatch):
    from property_app.health import health_payload

    monkeypatch.delenv("GIT_SHA", raising=False)
    assert health_payload()["git_sha"] is None


@pytest.mark.parametrize("path", ["/health", "/v1/health"])
def test_property_shared_health_routes(monkeypatch, path):
    from app.main import app

    monkeypatch.setenv("GIT_SHA", "deadbeef")
    with TestClient(app) as c:
        body = c.get(path).json()
    assert body == {"status": "ok", "version": version("property-shared"), "git_sha": "deadbeef"}


def test_propertydata_health_route(monkeypatch):
    from property_app.server import _AcceptNormalizer, create_http_app

    monkeypatch.setenv("GIT_SHA", "deadbeef")
    with TestClient(_AcceptNormalizer(create_http_app())) as c:
        body = c.get("/health").json()
    assert body["version"] == version("property-shared") and body["git_sha"] == "deadbeef"


def test_both_images_take_the_commit_as_a_build_argument():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for name in ("Dockerfile", "Dockerfile.app"):
        text = (root / name).read_text()
        assert "ARG GIT_SHA" in text and "ENV GIT_SHA=${GIT_SHA}" in text, name
    release = (root / ".github/workflows/release.yml").read_text()
    assert release.count("--git-sha ${{ github.sha }}") == 2


def test_deploy_passes_the_commit_and_refuses_anything_else():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "deploy_fly.py"
    spec = importlib.util.spec_from_file_location("deploy_fly_health", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    build_argv = module.build_argv

    argv = build_argv("propertydata", "fly.app.toml", git_sha="0123abcd")
    assert argv[argv.index("--build-arg") + 1] == "GIT_SHA=0123abcd"
    assert "--build-arg" not in build_argv("propertydata", "fly.app.toml")
    with pytest.raises(ValueError):
        build_argv("propertydata", "fly.app.toml", git_sha="main; echo")
