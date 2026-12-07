# Release and snapshot-refresh runbook

Two operations, deliberately independent. Confusing them is the main way this
goes wrong.

| | Changes | Needs a version bump | Needs a deploy |
|---|---|---|---|
| **Code release** | the image both apps run | yes | yes |
| **Snapshot refresh** | which PPD data is served | no | no |

A refresh publishes a new artifact and moves one pointer. It does not touch the
image, the app version or PyPI. See "the coupling to remove" at the end — one
constant currently breaks that separation.

## What is public in this document, and what must never be

This repository is public and `docs/ops/` already names the bucket, the key
labels, their fingerprint prefixes and Machine IDs. That is deliberate and safe:
the bucket is `IsPublic=false` so its name grants nothing, a key *label* is not a
key, and a SHA-256 prefix of a key id is not the id.

**Never in this or any repo file:** access key ids, secret access keys, Fly
tokens, OAuth tokens, the contents of `.env`. Credentials live in the owner's
desktop secret store and reach a process from there, never through a file, an
environment file, a build context or a command line.

---

## A. Code release

1. **Bump the version in three places.** They must agree or the reconcile job
   fails the release before it deploys anything:
   - `pyproject.toml` `version`
   - `server.json` `version`
   - `server.json` `packages[0].version`
2. **Regenerate the lockfile** — `uv lock`. `scripts/validate.sh` runs
   `uv lock --check` first and refuses otherwise.
3. **Write the CHANGELOG entry.** Breaking changes go in a
   `### Breaking Changes` section within a minor bump; this repo does not force
   a major bump for them.
4. **Open a PR, review, merge.**
5. **Publish a GitHub Release** on the merged commit:

   ```
   gh release create vX.Y.Z --title "vX.Y.Z — <summary>" --notes-file <notes>
   ```

   Release notes have historically been the CHANGELOG entry body. Tags are
   lightweight, so `--notes-from-tag` publishes nothing — do not use it.

**Publish the Release; never `fly deploy` locally.** `fly deploy` ships the
working directory, not a commit. `release.yml` does `actions/checkout@v4` and
deploys the tag, which is the only way to know what shipped.

The workflow then runs: validate → PyPI → both Fly deploys in parallel →
reconcile. The deploys retry with `--depot=false` after a Depot builder failure
(v1.15.1 lost an hour to one). The reconcile job polls both apps for the released
version and needs two consecutive agreeing rounds; **a reconcile failure means
the apps disagree**, which is the silent state it exists to catch.

---

## B. Snapshot refresh

### Cadence

HM Land Registry publishes `pp-complete.csv` monthly, around the 28th. The
coverage end a release implies is the **first of the publication month minus one
day** — a file published 28 August covers to 31 July.

`FRESHNESS_WARNING_DAYS = 45`, so a **monthly refresh keeps the artifact
permanently inside the freshness threshold**. Skip a month and the warning fires
by itself, in every response's provenance. The threshold is the reminder; it does
not need a calendar.

Registration lag is separate and much longer. Measured 2026-09-04 on the
full-history artifact: the most recent covered month held **29%** of a typical
month's sales, and months six back still only ~58%. Recent data is thin because
it does not exist yet, not because the snapshot is stale.

### Procedure

```bash
# 1. Has HMLR published? HEAD only, nothing downloaded.
uv run --extra snapshot python -m tools.ppd_snapshot check-release \
    --state ~/ppd-snapshot/release-state.json

# 2. Fetch and digest in one pass (evidence: "streamed-download"). ~11 min.
uv run --extra snapshot python -m tools.ppd_snapshot download \
    --dest ~/ppd-snapshot/pp-complete.csv --receipt ~/ppd-snapshot/receipt.json

# 3. Build, validate, package, verify, boot, promote. --coverage-to must equal
#    the coverage end the bound release implies, or it refuses before writing.
uv run --extra snapshot python -m tools.ppd_snapshot all \
    --csv ~/ppd-snapshot/pp-complete.csv \
    --work ~/ppd-snapshot/work --dist ~/ppd-snapshot/dist \
    --coverage-to <end of prior month> \
    --release-state ~/ppd-snapshot/release-state.json \
    --source-receipt ~/ppd-snapshot/receipt.json --memory 4GB

# 4. Offline verification of what was built. No upstream needed.
uv run --extra snapshot python -m tools.ppd_snapshot.nonlive_verify \
    --snapshot-dir ~/ppd-snapshot/work/boot-cache/snapshots/<version> \
    --report ~/ppd-snapshot/nonlive-<version>.json
```

`--work` and `--dist` must be on one filesystem. Version names are immutable: a
rebuild takes a new `v<timestamp>Z`, and a same-version/different-digest bundle
fails closed at boot.

### Publishing to Tigris

Bucket `ppd-snapshots-20260831`, prefix `ppd/`, endpoint `https://t3.storage.dev`.

Three keys, one bucket role each, in the owner's desktop secret store under
service `ppd-snapshot/tigris`:

| Entry | Role | `sha256(id)` prefix |
|---|---|---|
| `ppd-publisher-20260831` | Editor — publishing | `28f0cfb23ca7` |
| `ppd-property-shared-20260831` | ReadOnly — on the app | `054715071f55` |
| `ppd-propertydata-20260831` | ReadOnly | `5d43733c3a1e` |
| `ppd-publisher-20261207` | Editor — publishing (minted on `bch`) | `44bd0c116282` |
| `ppd-propertydata-20261207` | ReadOnly (minted on `bch`) | `53bb3c0f05b2` |

Each entry's value is JSON carrying `id`, `secret`, `bucket` and `name`. **Check
the fingerprint before publishing.** A ReadOnly key fails the first PUT with a
403 that is indistinguishable from a signing error, which is the one genuinely
confusing failure here.

**Order is the whole safety property:**

1. Upload the bundle **as a multipart upload**
2. **GET it back and verify** sha256 and byte length — catches a truncated upload
3. PUT the manifest
4. PUT `current.json` **last**

`current.json` is the single control point; every Machine reads it on next boot.
Stop at any point before step 4 and nothing has changed for anyone, because it
still names the previous manifest. This is not theoretical: on 2026-09-04 the
first publish attempt failed at step 1 after 8.5 minutes of transfer, and
production was untouched.

**The bundle must go up as multipart, not a single PUT.** A single PUT of the
1.19 GB bundle was rejected with `XAmzContentSHA256Mismatch` after transferring
the whole object — the server received a complete request whose body hashed
differently from the signed header. Small objects sign and upload fine by either
route, so the fault is in streaming a very large body as one request.

Multipart is what S3 clients do above ~100 MB anyway, and it is better here for
a reason beyond working: each part carries its own sha256 and is rejected on
arrival, so a corrupt transfer fails on the offending part in seconds instead of
at the end of the whole object. 64 MiB parts; S3's minimum is 5 MiB except for
the last. Abort the upload id if any part fails, or the incomplete upload lingers
and is billed.

Manifest and `current.json` are small enough for a single PUT.

**Run it with the publish tool,** which enforces that order and nothing else
(`tools/ppd_snapshot/publish.py`). It reads the key only from the keyring entry
you name, prints only its fingerprint, and refuses unless that matches
`--expect-fingerprint`. It also refuses a version whose manifest is already in
the bucket. Dry run is the default and makes read-only requests only:

```
uv run --extra snapshot --with secretstorage python -m tools.ppd_snapshot.publish \
    --dist /path/to/dist --key-entry ppd-publisher-20260831 \
    --expect-fingerprint 28f0cfb23ca7              # dry run: validate, GET current.json
#   ... same command plus --publish                # upload, read back, manifest, current.json
```

Run it inside the desktop login session (it needs the unlocked Secret Service
keyring). On failure part-way, it aborts the multipart upload and stops before
`current.json`, so nothing has changed for any Machine. It prints the previous
manifest name for rollback.

### Recovering without the laptop

The keys exist only in a desktop secret store, so a lost or absent machine
should not stop a refresh. Any Linux desktop with the repo can take over. Mint
new bucket-scoped keys with the Tigris CLI, which runs from npm with nothing
installed globally:

```
npx -y @tigrisdata/cli login oauth
npx -y @tigrisdata/cli access-keys create ppd-publisher-<date> \
    --bucket ppd-snapshots-20260831 --role Editor
npx -y @tigrisdata/cli access-keys create ppd-propertydata-<date> \
    --bucket ppd-snapshots-20260831 --role ReadOnly
npx -y @tigrisdata/cli access-keys get <tid>      # confirm the bucket role
```

The secret is shown once. **Never use `--env` or `--export`**: they write the
secret to a file or a shell. Store each key straight into the keyring. The
command prompts for the value, so paste the JSON (`id`, `secret`, `bucket`,
`name`) there, never on a command line:

```
secret-tool store --label ppd-publisher-<date> \
    service ppd-snapshot/tigris account ppd-publisher-<date>
```

Record each new key's fingerprint (`sha256(id)` prefix, printed by the publish
tool) in the key table above. Read-only keys reach Fly the same way as before:
`fly secrets import --stage` on stdin, then `fly secrets deploy`. Keep the
laptop's keys until the owner revokes them with
`npx -y @tigrisdata/cli access-keys delete <tid>`.

### Activating

```
fly machine restart <machine id> -a property-shared
```

There is no hot refresh — activation is at process start only. `/tmp` is
ephemeral, so the Machine re-materializes the artifact: ~150 s for a 1.19 GB
bundle at the measured 63.6 Mbit/s. Boot is non-blocking, so the app is ready in
~10 s and serves the live source meanwhile — which, while that source is
degraded, means PPD data is briefly unavailable rather than merely stale.

Confirm with `/v1/meta`: `routable: true`, and `coverage_from`/`coverage_to`
showing the new window.

**Rollback** is `current.json` back to the previous manifest plus a restart. The
snapshot is derived and disposable; there is no migration.

---

## Which app serves the snapshot

| App | Snapshot serving | Gate |
|---|---|---|
| `property-shared` (2 GB) | **On** since v1.19.0 (`PPD_SNAPSHOT_ENABLED`, S3 secrets, read-only key `ppd-property-shared-20260831`). Check `/v1/meta`. | enabled 2026-09-04 (v1.19.0) |
| `propertydata` (512 MB, MCP App) | **Off.** No `PPD_SNAPSHOT_*` secrets, so every PPD call goes to live SPARQL and stalls when Land Registry degrades. | G1b not yet run |

Activating step above restarts `property-shared` only. `propertydata` needs its
own G1b first ([routing spec](../design/ppd-source-routing.md) §7, "Passing G1a
authorises neither `propertydata` nor Stage 3"): stage the four S3 values with
the existing read-only key `ppd-propertydata-20260831` plus
`PPD_SNAPSHOT_SHADOW_ENABLED=1`, measure boot, disk and memory with routing off,
and only then set `PPD_SNAPSHOT_ENABLED`. A local run of the real app capped at
440 MB (7 Dec 2026, artifact `v20261207T010534Z`) stayed under ~290 MB
anonymous memory over 600 calls with no OOM; that is a rehearsal, not G1b.

The detailed rollout record (phases A–E, G1a measurements, the credential
procedure) was removed from `main` with the other internal ops records. It is
preserved at tag `v1.21.0`:

```
git show v1.21.0:docs/ops/2026-08-31-ppd-snapshot-rollout.md
git show v1.21.0:docs/ops/2026-08-31-private-snapshot-delivery.md
git show v1.21.0:docs/ops/ppd-stage1-shadow-runbook.md
```

---

## The coupling to remove

`tools/ppd_snapshot/boot_only_verify.py` hardcodes `EXPECTED_BUNDLE_BYTES` and
the review that created it deliberately made it non-overridable from the CLI. So
every new artifact makes that verifier report `cold_run_valid: false` until
someone edits a constant and ships an image — dragging a code release into every
snapshot refresh, which is exactly the separation this runbook opens with.

It affects only the out-of-band verifier, never the serving path, so nothing is
blocked. It should be derived from the manifest rather than pinned.

A **Fly Volume** would also remove the ~150 s re-materialization: the boot path
already reuses an existing materialization when the digest matches, and
`PPD_SNAPSHOT_CACHE_DIR` is configurable. The specification currently states that
neither app declares a Volume, and G1a was measured on ephemeral rootfs, so that
assumption changes with it.
