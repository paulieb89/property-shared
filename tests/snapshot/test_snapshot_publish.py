"""Publish-tool tests: botocore Stubber and fake keyrings only, no network."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pytest

botocore = pytest.importorskip("botocore")
from botocore.response import StreamingBody  # noqa: E402
from botocore.stub import ANY, Stubber  # noqa: E402

from tools.ppd_snapshot import publish as pub  # noqa: E402

VERSION = "v20261207T010534Z"
KEY_ID = "tid_TESTKEYID_do_not_leak"
SECRET = "tsec_TESTSECRET_do_not_leak"
BUCKET = "ppd-snapshots-20260831"
BUNDLE = b"0123456789abcdefghij-bundle-bytes"  # 33 bytes -> parts of 10


def _keyring(entries: dict):
    calls = []

    def lookup(service, account):
        calls.append((service, account))
        return [json.dumps(v).encode() for v in entries.get((service, account), [])]
    lookup.calls = calls
    return lookup


def _entry(**over):
    value = {"id": KEY_ID, "secret": SECRET, "bucket": BUCKET, "name": "test-publisher"}
    value.update(over)
    return value


FP = hashlib.sha256(KEY_ID.encode()).hexdigest()[:12]


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    d = tmp_path / "dist"
    d.mkdir()
    (d / f"snapshot-{VERSION}.tar.zst").write_bytes(BUNDLE)
    manifest = {
        "snapshot_version": VERSION,
        "bundle_object": f"snapshot-{VERSION}.tar.zst",
        "bundle_sha256": hashlib.sha256(BUNDLE).hexdigest(),
        "bundle_bytes": len(BUNDLE),
        "parquet_files": 1,
        "rows": 3,
    }
    (d / f"manifest-{VERSION}.json").write_text(json.dumps(manifest))
    (d / "current.json").write_text(json.dumps({"current_manifest": f"manifest-{VERSION}.json"}))
    return d


@pytest.fixture
def client():
    key = pub.TigrisKey(name="t", bucket=BUCKET, access_key_id=KEY_ID, secret_access_key=SECRET)
    c = pub.make_client(key)
    return c


def _body(data: bytes) -> StreamingBody:
    return StreamingBody(io.BytesIO(data), len(data))


def _not_found(stub, method, key):
    stub.add_client_error(method, service_error_code="404" if method == "head_object" else "NoSuchKey",
                          http_status_code=404, expected_params={"Bucket": BUCKET, "Key": key})


def _preflight(stub, *, current=b'{"current_manifest": "manifest-vOLD.json"}'):
    stub.add_response("get_object", {"Body": _body(current)},
                      {"Bucket": BUCKET, "Key": "ppd/current.json"})
    _not_found(stub, "head_object", f"ppd/manifest-{VERSION}.json")


def _uploads(stub, *, fail_part=None):
    key = f"ppd/snapshot-{VERSION}.tar.zst"
    stub.add_response("create_multipart_upload", {"UploadId": "up-1"},
                      {"Bucket": BUCKET, "Key": key, "ContentType": "application/zstd"})
    for n, chunk in enumerate([BUNDLE[i:i + 10] for i in range(0, len(BUNDLE), 10)], 1):
        params = {"Bucket": BUCKET, "Key": key, "UploadId": "up-1", "PartNumber": n, "Body": chunk}
        if n == fail_part:
            stub.add_client_error("upload_part", service_error_code="InternalError",
                                  http_status_code=500, expected_params=params)
            stub.add_response("abort_multipart_upload", {},
                              {"Bucket": BUCKET, "Key": key, "UploadId": "up-1"})
            return
        stub.add_response("upload_part", {"ETag": f'"e{n}"'}, params)
    stub.add_response("complete_multipart_upload", {},
                      {"Bucket": BUCKET, "Key": key, "UploadId": "up-1", "MultipartUpload": ANY})


def _run(dist, client, capsys, *extra, lookup=None):
    lookup = lookup or _keyring({(pub.KEYRING_SERVICE, "pub"): [_entry()]})
    code = pub.main(["--dist", str(dist), "--key-entry", "pub",
                     "--expect-fingerprint", FP, *extra],
                    lookup=lookup, client_factory=lambda _k: client)
    out = capsys.readouterr()
    return code, out.out + out.err


def _assert_no_secret(text: str):
    assert KEY_ID not in text and SECRET not in text


def test_publish_runs_the_runbook_in_order(dist, client, capsys, monkeypatch):
    monkeypatch.setattr(pub, "PART_BYTES", 10)
    with Stubber(client) as stub:
        _preflight(stub)
        _uploads(stub)
        stub.add_response("get_object", {"Body": _body(BUNDLE)},
                          {"Bucket": BUCKET, "Key": f"ppd/snapshot-{VERSION}.tar.zst"})
        stub.add_response("put_object", {}, {"Bucket": BUCKET, "Key": f"ppd/manifest-{VERSION}.json",
                                             "Body": ANY, "ContentType": "application/json"})
        stub.add_response("put_object", {}, {"Bucket": BUCKET, "Key": "ppd/current.json",
                                             "Body": (dist / "current.json").read_bytes(),
                                             "ContentType": "application/json"})
        # main() uses the module default part size via publish(); pass through.
        code, text = _run(dist, client, capsys, "--publish")
        stub.assert_no_pending_responses()
    assert code == 0, text
    assert "Rollback: PUT current.json naming manifest-vOLD.json" in text
    _assert_no_secret(text)


def test_part_failure_aborts_and_writes_nothing_else(dist, client, capsys, monkeypatch):
    monkeypatch.setattr(pub, "PART_BYTES", 10)
    with Stubber(client) as stub:
        _preflight(stub)
        _uploads(stub, fail_part=2)
        code, text = _run(dist, client, capsys, "--publish")
        stub.assert_no_pending_responses()  # abort was called; no manifest/current PUT
    assert code == 2
    assert "failed at part 2" in text and "aborted" in text
    _assert_no_secret(text)


def test_readback_mismatch_stops_before_manifest(dist, client, capsys, monkeypatch):
    monkeypatch.setattr(pub, "PART_BYTES", 10)
    with Stubber(client) as stub:
        _preflight(stub)
        _uploads(stub)
        stub.add_response("get_object", {"Body": _body(BUNDLE[:-1] + b"X")},
                          {"Bucket": BUCKET, "Key": f"ppd/snapshot-{VERSION}.tar.zst"})
        code, text = _run(dist, client, capsys, "--publish")
        stub.assert_no_pending_responses()  # and Stubber would raise on any put_object
    assert code == 2
    assert "stopping before the manifest" in text


def test_truncated_readback_stops_before_manifest(dist, client, capsys, monkeypatch):
    monkeypatch.setattr(pub, "PART_BYTES", 10)
    with Stubber(client) as stub:
        _preflight(stub)
        _uploads(stub)
        stub.add_response("get_object", {"Body": _body(BUNDLE[:5])},
                          {"Bucket": BUCKET, "Key": f"ppd/snapshot-{VERSION}.tar.zst"})
        code, text = _run(dist, client, capsys, "--publish")
    assert code == 2 and "5 bytes" in text


def test_dry_run_is_the_default_and_makes_zero_writes(dist, client, capsys):
    sent = []
    client.meta.events.register("before-call.s3", lambda model, **_: sent.append(model.name))
    with Stubber(client) as stub:
        _preflight(stub)
        code, text = _run(dist, client, capsys)
        stub.assert_no_pending_responses()
    assert code == 0, text
    assert set(sent) <= {"GetObject", "HeadObject"}
    assert "dry run: no writes made" in text
    _assert_no_secret(text)


def test_existing_manifest_is_refused(dist, client, capsys):
    with Stubber(client) as stub:
        stub.add_response("get_object", {"Body": _body(b'{"current_manifest": "x.json"}')},
                          {"Bucket": BUCKET, "Key": "ppd/current.json"})
        stub.add_response("head_object", {}, {"Bucket": BUCKET, "Key": f"ppd/manifest-{VERSION}.json"})
        code, text = _run(dist, client, capsys, "--publish")
        stub.assert_no_pending_responses()
    assert code == 2 and "immutable" in text


def test_fingerprint_mismatch_refuses_before_any_request(dist, capsys):
    made = []
    code = pub.main(["--dist", str(dist), "--key-entry", "pub",
                     "--expect-fingerprint", "deadbeefdead", "--publish"],
                    lookup=_keyring({(pub.KEYRING_SERVICE, "pub"): [_entry()]}),
                    client_factory=lambda k: made.append(k))
    text = "".join(capsys.readouterr())
    assert code == 2 and "does not match" in text
    assert made == []
    _assert_no_secret(text)


def test_short_fingerprint_is_refused(dist, capsys):
    code = pub.main(["--dist", str(dist), "--key-entry", "pub", "--expect-fingerprint", FP[:4]],
                    lookup=_keyring({(pub.KEYRING_SERVICE, "pub"): [_entry()]}),
                    client_factory=lambda k: pytest.fail("no client before the check"))
    assert code == 2


def test_forbidden_read_fails_closed_without_leaking(dist, client, capsys):
    with Stubber(client) as stub:
        stub.add_client_error("get_object", service_error_code="InvalidAccessKeyId",
                              http_status_code=403,
                              service_message=f"key {KEY_ID} unknown")
        code, text = _run(dist, client, capsys)
    assert code == 2
    assert "InvalidAccessKeyId (HTTP 403)" in text
    _assert_no_secret(text)


def test_keyring_lookup_uses_the_fixed_service_and_entry(dist, client, capsys):
    lookup = _keyring({(pub.KEYRING_SERVICE, "pub"): [_entry()]})
    with Stubber(client) as stub:
        _preflight(stub)
        _run(dist, client, capsys, lookup=lookup)
    assert lookup.calls == [("ppd-snapshot/tigris", "pub")]


@pytest.mark.parametrize("entries,needle", [
    ({}, "no keyring item"),
    ({(pub.KEYRING_SERVICE, "pub"): [_entry(), _entry()]}, "expected exactly one"),
    ({(pub.KEYRING_SERVICE, "pub"): [_entry(secret="")]}, "lacks secret"),
    ({(pub.KEYRING_SERVICE, "pub"): [_entry(bucket="Bad_Bucket")]}, "invalid bucket"),
])
def test_bad_keyring_entries_are_refused(dist, capsys, entries, needle):
    code = pub.main(["--dist", str(dist), "--key-entry", "pub", "--expect-fingerprint", FP],
                    lookup=_keyring(entries), client_factory=lambda k: pytest.fail("no client"))
    text = "".join(capsys.readouterr())
    assert code == 2 and needle in text
    _assert_no_secret(text)


def test_no_credential_flag_or_env_is_accepted(dist, monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "env-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "env-secret")
    with pytest.raises(SystemExit):
        pub.main(["--dist", str(dist), "--key-entry", "pub", "--expect-fingerprint", FP,
                  "--secret", "x"])
    key = pub.load_key("pub", lookup=_keyring({(pub.KEYRING_SERVICE, "pub"): [_entry()]}))
    creds = pub.make_client(key)._request_signer._credentials
    assert creds.access_key == KEY_ID


def test_key_repr_hides_credentials():
    key = pub.TigrisKey(name="n", bucket=BUCKET, access_key_id=KEY_ID, secret_access_key=SECRET)
    _assert_no_secret(repr(key) + str(key))


def test_local_bundle_digest_mismatch_is_refused(dist, capsys):
    (dist / f"snapshot-{VERSION}.tar.zst").write_bytes(BUNDLE[:-1] + b"Z")
    code = pub.main(["--dist", str(dist), "--key-entry", "pub", "--expect-fingerprint", FP],
                    lookup=pytest.fail, client_factory=pytest.fail)
    assert code == 2 and "manifest declares" in "".join(capsys.readouterr())


def test_current_json_must_name_the_manifest(dist, capsys):
    (dist / "current.json").write_text('{"current_manifest": "../etc/passwd"}')
    code = pub.main(["--dist", str(dist), "--key-entry", "pub", "--expect-fingerprint", FP],
                    lookup=pytest.fail, client_factory=pytest.fail)
    assert code == 2


def test_requests_outside_the_pinned_endpoint_are_refused():
    guard = pub._pin_endpoint(pub.TIGRIS_ENDPOINT, BUCKET)

    class Req:
        url = f"{pub.TIGRIS_ENDPOINT}/{BUCKET}/ppd/current.json"
    guard(Req())
    Req.url = "https://evil.example/ppd-snapshots-20260831/ppd/current.json"
    with pytest.raises(pub.PublishError):
        guard(Req())
    Req.url = f"{pub.TIGRIS_ENDPOINT}/other-bucket/x"
    with pytest.raises(pub.PublishError):
        guard(Req())


def test_client_is_pinned_and_signs_payloads():
    key = pub.TigrisKey(name="n", bucket=BUCKET, access_key_id=KEY_ID, secret_access_key=SECRET)
    c = pub.make_client(key)
    assert c.meta.endpoint_url == pub.TIGRIS_ENDPOINT
    assert c.meta.region_name == "auto"
    assert c.meta.config.s3["payload_signing_enabled"] is True
