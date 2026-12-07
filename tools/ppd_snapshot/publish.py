"""Publish a packaged PPD snapshot to Tigris, in the runbook's order.

    uv run --extra snapshot --with secretstorage \\
        python -m tools.ppd_snapshot.publish \\
        --dist /path/to/dist \\
        --key-entry ppd-publisher-20260831 \\
        --expect-fingerprint 28f0cfb23ca7            # dry run (the default)

    ... the same, plus --publish                     # real upload

**Order is the whole safety property** (docs/ops/release-and-refresh-runbook.md):

1. multipart upload of the bundle, 64 MiB parts, each part's body sha256
   signed into its request so a corrupt part is rejected on arrival; the upload
   id is aborted on any failure;
2. a streamed GET of the uploaded bundle, checked against the manifest's
   sha256 and byte length;
3. PUT the manifest;
4. PUT ``current.json`` **last**: the single control point every Machine reads
   at boot. Stopping anywhere before step 4 changes nothing for anyone.

Credentials come **only** from the desktop Secret Service keyring
(``service=ppd-snapshot/tigris``, ``account=<--key-entry>``), as JSON carrying
``id``, ``secret``, ``bucket`` and ``name``. There is deliberately no flag,
environment variable or file that supplies a key, and neither the id nor the
secret is ever printed: the operator sees only ``sha256(id)[:12]``, which must
match ``--expect-fingerprint`` before any request is made. A ReadOnly key fails
the first PUT with a 403 indistinguishable from a signing error, so the
fingerprint check is what tells the operator they picked the publisher key.

The endpoint is pinned to ``https://t3.storage.dev`` (region ``auto``); a
request to any other location is refused before it is sent, and redirects are
never followed. Versions are immutable: if the bucket already holds this
version's manifest the publish is refused.

The dry run (default) validates the local dist directory, resolves the keyring
entry, checks the fingerprint and makes only read-only requests (GET of the
remote ``current.json``, HEAD of this version's manifest). It writes nothing.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from property_core.snapshot.models import SnapshotManifest, validate_component

TIGRIS_ENDPOINT = "https://t3.storage.dev"
REGION = "auto"
KEYRING_SERVICE = "ppd-snapshot/tigris"
DEFAULT_PREFIX = "ppd"
PART_BYTES = 64 * 1024 * 1024
READ_CHUNK = 1024 * 1024
FINGERPRINT_CHARS = 12
MIN_EXPECTED_FINGERPRINT = 8
CURRENT_OBJECT = "current.json"

_BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
_HEX = re.compile(r"^[0-9a-f]+$")


class PublishError(Exception):
    """A refusal or failure. Messages never carry credential material."""


# --------------------------------------------------------------------------
# Credentials


@dataclass(frozen=True)
class TigrisKey:
    """A keyring entry. ``repr`` and ``str`` never show the id or secret."""

    name: str
    bucket: str
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.access_key_id)

    def __str__(self) -> str:  # pragma: no cover - same as repr
        return repr(self)


def fingerprint(access_key_id: str) -> str:
    return hashlib.sha256(access_key_id.encode()).hexdigest()[:FINGERPRINT_CHARS]


KeyringLookup = Callable[[str, str], list]
"""(service, account) -> list of secret byte strings for matching items."""


def secret_service_lookup(service: str, account: str) -> list:
    """Read matching items from the Secret Service default collection."""
    try:
        import secretstorage
    except ImportError:
        raise PublishError(
            "the Secret Service client is not installed; run with "
            "`uv run --extra snapshot --with secretstorage python -m "
            "tools.ppd_snapshot.publish ...`") from None
    try:
        conn = secretstorage.dbus_init()
        collection = secretstorage.get_default_collection(conn)
    except Exception as exc:  # D-Bus/no session: say so, without detail
        raise PublishError(
            f"cannot reach the Secret Service ({type(exc).__name__}); run this "
            "inside the desktop login session") from None
    if collection.is_locked():
        raise PublishError("the default keyring is locked; unlock it and retry")
    items = collection.search_items({"service": service, "account": account})
    return [item.get_secret() for item in items]


def load_key(entry: str, *, lookup: KeyringLookup = secret_service_lookup) -> TigrisKey:
    """Resolve one keyring entry into a key, or refuse without echoing it."""
    validate_component(entry, "--key-entry", reserved=False)
    secrets = lookup(KEYRING_SERVICE, entry)
    if not secrets:
        raise PublishError(
            f"no keyring item with service={KEYRING_SERVICE} account={entry}")
    if len(secrets) > 1:
        raise PublishError(
            f"{len(secrets)} keyring items match service={KEYRING_SERVICE} "
            f"account={entry}; expected exactly one")
    try:
        raw = secrets[0]
        data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (ValueError, UnicodeDecodeError):
        raise PublishError(f"keyring entry {entry} is not JSON") from None
    if not isinstance(data, dict):
        raise PublishError(f"keyring entry {entry} is not a JSON object")
    missing = sorted(k for k in ("id", "secret", "bucket", "name")
                     if not isinstance(data.get(k), str) or not data.get(k))
    if missing:
        raise PublishError(f"keyring entry {entry} lacks {', '.join(missing)}")
    if not _BUCKET.match(data["bucket"]):
        raise PublishError(f"keyring entry {entry} names an invalid bucket")
    return TigrisKey(name=data["name"], bucket=data["bucket"],
                     access_key_id=data["id"], secret_access_key=data["secret"])


def check_fingerprint(key: TigrisKey, expected: str) -> None:
    want = (expected or "").strip().lower()
    if len(want) < MIN_EXPECTED_FINGERPRINT or not _HEX.match(want):
        raise PublishError(
            f"--expect-fingerprint must be at least {MIN_EXPECTED_FINGERPRINT} "
            "hex characters of sha256(id)")
    if not key.fingerprint.startswith(want[:FINGERPRINT_CHARS]):
        raise PublishError(
            f"key fingerprint {key.fingerprint} does not match the expected "
            f"{want}; refusing (wrong keyring entry?)")


# --------------------------------------------------------------------------
# Local release


@dataclass(frozen=True)
class LocalRelease:
    dist: Path
    manifest: SnapshotManifest
    manifest_name: str
    manifest_bytes: bytes
    current_bytes: bytes
    bundle_path: Path


def _measure(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    length = 0
    with open(path, "rb") as fh:
        while chunk := fh.read(READ_CHUNK):
            digest.update(chunk)
            length += len(chunk)
    return length, digest.hexdigest()


def load_release(dist: Path) -> LocalRelease:
    """Validate a dist directory exactly as a Machine would read it."""
    dist = Path(dist)
    current_path = dist / CURRENT_OBJECT
    if not current_path.is_file():
        raise PublishError(f"{current_path} does not exist")
    current_bytes = current_path.read_bytes()
    try:
        current = json.loads(current_bytes)
        manifest_name = validate_component(current["current_manifest"],
                                           "current_manifest", reserved=False)
    except (ValueError, KeyError, TypeError):
        raise PublishError(f"{current_path} does not name a manifest") from None
    if not manifest_name.startswith("manifest-") or not manifest_name.endswith(".json"):
        raise PublishError(f"{current_path} names {manifest_name!r}, not a manifest")
    manifest_path = dist / manifest_name
    if not manifest_path.is_file():
        raise PublishError(f"{manifest_path} does not exist")
    manifest_bytes = manifest_path.read_bytes()
    try:
        manifest = SnapshotManifest.model_validate_json(manifest_bytes)
    except ValueError as exc:
        raise PublishError(f"{manifest_name} is not a valid manifest: {exc}") from None
    if manifest_name != f"manifest-{manifest.snapshot_version}.json":
        raise PublishError(
            f"{manifest_name} declares version {manifest.snapshot_version}")
    bundle_path = dist / manifest.bundle_object
    if not bundle_path.is_file():
        raise PublishError(f"{bundle_path} does not exist")
    length, digest = _measure(bundle_path)
    if length != manifest.bundle_bytes:
        raise PublishError(f"{bundle_path.name} is {length} bytes, manifest "
                           f"declares {manifest.bundle_bytes}")
    if digest != manifest.bundle_sha256:
        raise PublishError(f"{bundle_path.name} sha256 is {digest}, manifest "
                           f"declares {manifest.bundle_sha256}")
    return LocalRelease(dist=dist, manifest=manifest, manifest_name=manifest_name,
                        manifest_bytes=manifest_bytes, current_bytes=current_bytes,
                        bundle_path=bundle_path)


# --------------------------------------------------------------------------
# Remote


def _pin_endpoint(endpoint: str, bucket: str):
    allowed = f"{endpoint}/{bucket}/"

    def guard(request, **_kwargs):
        url = getattr(request, "url", "")
        if not url.startswith(allowed):
            raise PublishError("refusing a request outside the pinned Tigris "
                               "endpoint and bucket")
    return guard


def make_client(key: TigrisKey, *, endpoint: str = TIGRIS_ENDPOINT):
    """A botocore S3 client signed SigV4 (region auto), pinned to Tigris."""
    try:
        import botocore.session
        from botocore.config import Config
    except ImportError:
        raise PublishError("botocore is missing; run with --extra snapshot") from None
    # Endpoint, region and credentials are all explicit, and shared config
    # files are not read; the before-send guard below is the backstop.
    session = botocore.session.Session()
    session.set_config_variable("credentials_file", "/dev/null")
    session.set_config_variable("config_file", "/dev/null")
    client = session.create_client(
        "s3",
        endpoint_url=endpoint,
        region_name=REGION,
        aws_access_key_id=key.access_key_id,
        aws_secret_access_key=key.secret_access_key,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path", "payload_signing_enabled": True},
            retries={"total_max_attempts": 1},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    client.meta.events.register("before-send.s3", _pin_endpoint(endpoint, key.bucket))
    return client


def _error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        err = response.get("Error") or {}
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        code = err.get("Code") or "error"
        return f"{code} (HTTP {status})" if status else str(code)
    if isinstance(exc, PublishError):
        return str(exc)
    return type(exc).__name__


def _is_missing(exc: BaseException) -> bool:
    response = getattr(exc, "response", None) or {}
    code = str((response.get("Error") or {}).get("Code", ""))
    status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return code in {"404", "NoSuchKey", "NotFound"} or status == 404


@dataclass
class Remote:
    client: Any
    bucket: str
    prefix: str = DEFAULT_PREFIX
    log: Callable[[str], None] = print

    def key(self, name: str) -> str:
        validate_component(name, "object name", reserved=False)
        return f"{self.prefix}/{name}" if self.prefix else name

    def current(self) -> Optional[dict]:
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=self.key(CURRENT_OBJECT))
        except Exception as exc:
            if _is_missing(exc):
                return None
            raise PublishError(f"GET {self.key(CURRENT_OBJECT)} failed: "
                               f"{_error_code(exc)}") from None
        body = resp["Body"].read(64 * 1024)
        try:
            return json.loads(body)
        except ValueError:
            raise PublishError("remote current.json is not JSON") from None

    def exists(self, name: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self.key(name))
        except Exception as exc:
            if _is_missing(exc):
                return False
            raise PublishError(f"HEAD {self.key(name)} failed: "
                               f"{_error_code(exc)}") from None
        return True

    def put_small(self, name: str, body: bytes) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=self.key(name), Body=body,
                                   ContentType="application/json")
        except Exception as exc:
            raise PublishError(f"PUT {self.key(name)} failed: "
                               f"{_error_code(exc)}") from None

    def upload_bundle(self, path: Path, name: str, *,
                      part_bytes: Optional[int] = None) -> None:
        part_bytes = part_bytes or PART_BYTES
        key = self.key(name)
        try:
            created = self.client.create_multipart_upload(
                Bucket=self.bucket, Key=key, ContentType="application/zstd")
        except Exception as exc:
            raise PublishError(f"starting the multipart upload failed: "
                               f"{_error_code(exc)}") from None
        upload_id = created["UploadId"]
        parts = []
        try:
            with open(path, "rb") as fh:
                number = 0
                while body := fh.read(part_bytes):
                    number += 1
                    resp = self.client.upload_part(
                        Bucket=self.bucket, Key=key, UploadId=upload_id,
                        PartNumber=number, Body=body)
                    parts.append({"PartNumber": number, "ETag": resp["ETag"]})
                    self.log(f"  part {number}: {len(body)} bytes")
            if not parts:
                raise PublishError("bundle is empty")
            self.client.complete_multipart_upload(
                Bucket=self.bucket, Key=key, UploadId=upload_id,
                MultipartUpload={"Parts": parts})
        except BaseException as exc:
            try:
                self.client.abort_multipart_upload(
                    Bucket=self.bucket, Key=key, UploadId=upload_id)
                aborted = "aborted"
            except Exception as abort_exc:
                aborted = (f"ABORT FAILED ({_error_code(abort_exc)}); abort upload "
                           f"id {upload_id} by hand or it lingers and is billed")
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise PublishError(f"bundle upload failed at part {len(parts) + 1}: "
                               f"{_error_code(exc)}; upload {aborted}") from None

    def verify_bundle(self, name: str, *, sha256: str, length: int) -> None:
        key = self.key(name)
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
            digest = hashlib.sha256()
            got = 0
            body = resp["Body"]
            while chunk := body.read(READ_CHUNK):
                digest.update(chunk)
                got += len(chunk)
        except Exception as exc:
            raise PublishError(f"read-back GET {key} failed: {_error_code(exc)}") from None
        if got != length:
            raise PublishError(f"read-back of {key} is {got} bytes, manifest "
                               f"declares {length}; stopping before the manifest")
        if digest.hexdigest() != sha256:
            raise PublishError(f"read-back of {key} has sha256 {digest.hexdigest()}, "
                               f"manifest declares {sha256}; stopping before the manifest")


# --------------------------------------------------------------------------
# Orchestration


def publish(release: LocalRelease, remote: Remote, *, dry_run: bool,
            part_bytes: Optional[int] = None) -> dict:
    """Run the runbook. Caller has already checked the key fingerprint."""
    log = remote.log
    m = release.manifest
    current = remote.current()
    previous = (current or {}).get("current_manifest")
    log(f"remote current.json: {previous or '(none)'}")
    if remote.exists(release.manifest_name):
        raise PublishError(f"{remote.key(release.manifest_name)} already exists; "
                           "versions are immutable, rebuild with a new version")
    if dry_run:
        log("dry run: no writes made. Re-run with --publish to upload:")
        log(f"  1. multipart {m.bundle_object} ({m.bundle_bytes} bytes)")
        log("  2. GET it back, verify sha256 and length")
        log(f"  3. PUT {release.manifest_name}")
        log(f"  4. PUT {CURRENT_OBJECT} -> {release.manifest_name}")
        return {"dry_run": True, "previous": previous}
    log(f"1/4 uploading {m.bundle_object} as multipart")
    remote.upload_bundle(release.bundle_path, m.bundle_object, part_bytes=part_bytes)
    log("2/4 reading the bundle back")
    remote.verify_bundle(m.bundle_object, sha256=m.bundle_sha256, length=m.bundle_bytes)
    log(f"3/4 PUT {release.manifest_name}")
    remote.put_small(release.manifest_name, release.manifest_bytes)
    log(f"4/4 PUT {CURRENT_OBJECT} (the switch)")
    remote.put_small(CURRENT_OBJECT, release.current_bytes)
    log(f"published {m.snapshot_version}. Rollback: PUT current.json naming "
        f"{previous or '(no previous manifest)'}")
    return {"dry_run": False, "previous": previous}


def main(argv: Optional[Sequence[str]] = None, *,
         lookup: KeyringLookup = secret_service_lookup,
         client_factory: Callable[[TigrisKey], Any] = make_client) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ppd_snapshot.publish",
        description="Publish a packaged PPD snapshot to Tigris (dry run by default).")
    parser.add_argument("--dist", required=True, type=Path,
                        help="dist directory holding current.json, the manifest and bundle")
    parser.add_argument("--key-entry", required=True,
                        help=f"keyring account under service={KEYRING_SERVICE}")
    parser.add_argument("--expect-fingerprint", required=True,
                        help="sha256(id) prefix the key must have (see the runbook)")
    parser.add_argument("--prefix", default=DEFAULT_PREFIX)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="publish", action="store_false",
                      help="validate and make read-only requests only (default)")
    mode.add_argument("--publish", dest="publish", action="store_true",
                      help="upload: bundle, read-back, manifest, current.json last")
    parser.set_defaults(publish=False)
    args = parser.parse_args(argv)
    try:
        prefix = "/".join(validate_component(p, "--prefix", reserved=False)
                          for p in args.prefix.split("/")) if args.prefix else ""
        release = load_release(args.dist)
        m = release.manifest
        print(f"local: {m.snapshot_version} {m.bundle_object} {m.bundle_bytes} B "
              f"sha256 {m.bundle_sha256} - verified")
        key = load_key(args.key_entry, lookup=lookup)
        print(f"key: entry {args.key_entry}, name {key.name}, bucket {key.bucket}, "
              f"fingerprint {key.fingerprint}")
        check_fingerprint(key, args.expect_fingerprint)
        print(f"fingerprint matches; endpoint {TIGRIS_ENDPOINT} region {REGION}, "
              f"prefix {prefix or '(none)'}")
        remote = Remote(client_factory(key), key.bucket, prefix)
        publish(release, remote, dry_run=not args.publish)
    except PublishError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
