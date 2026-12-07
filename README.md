# Commission rule version approval workflow

Versioned commission rule sets with a four-eyes approval workflow and a daily
activation job. Commission rules (rates, tiers, payees) change on a schedule, so
every change is a *version*: it is drafted, submitted, reviewed by someone other
than the submitter, and only becomes the effective rule set on its
`effective_from` date. When the next version takes over, the previous one is
closed with an `effective_to` date instead of being overwritten, which keeps the
commission history auditable.

- Python 3.11, FastAPI, SQLAlchemy 2.0, Alembic, PostgreSQL 16
- Times are timezone-aware and handled in UTC end to end; `effective_from` /
  `effective_to` are dates, because commission periods are business days.
- Money and rates are integers: amounts in cents, rates in basis points.

## Domain model

| Table | Purpose |
| --- | --- |
| `commission_rule_version` | one row per version: status, effective window, submit/approve/reject/withdraw/activate timestamps, `content_hash` |
| `commission_rule_line` | rule rows of a version, `rule_key` unique per version, `payload` JSONB validated against a JSON Schema |
| `audit_log` | configuration-change trail, one row per workflow action, written in the same transaction as the change |
| `notification` | in-app notifications for the submitter and for the sales reps in the rule scope |

All four tables carry the shared columns `id (uuid)`, `org_id`, `site_id`,
`created_at`, `created_by`, `updated_at`, `deleted_at` (soft delete).

### Status machine

```
draft --submit--> pending_approval --approve--> approved --activation job--> active --next activation--> superseded
                        |  |
                 reject-+  +-withdraw (submitter only)
                        v
                    rejected --copy-as-draft--> draft (new version_no)
```

`approved` is a waiting state: the approver has signed off and
`content_hash` is frozen, but the rule set is not used for commissions until the
activation job moves it to `active` on its `effective_from` date.

## Quick start

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# any PostgreSQL 16 database you control
createdb commission_rules
export DATABASE_URL="postgresql+psycopg://<your-account>@db.internal.example:5432/commission_rules"

python -m alembic upgrade head

# local development only: use the header identity stub.
# Without it (or with IAM_MODE=real) the API is fail-closed and answers 503.
export IAM_MODE=stub
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Configuration is read-only environment variables (`app/config.py`):

| Variable | Meaning |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy URL of the application database |
| `TEST_DATABASE_URL` | disposable database used by pytest; the suite refuses to run without it |
| `IAM_MODE` | `real` (default) or `stub`; only `stub` enables the request-header identity stub. Any other value is treated as `real` |
| `TRK_NOW` | optional fixed ISO-8601 instant, for demos and manual replay of the scheduler |
| `SQL_ECHO` | `true` to log SQL |

No credentials are committed; `.env.example` documents the names only.

## API

Base path: `/api/admin/commission/versions`. Errors share one envelope:
`{"error": {"code", "message", "details"}}` with `403` for missing permissions /
self-approval, `404` for a version of another org, `409` for an invalid status
transition, `422` for rule-data validation.

| Method & path | Effect | Rules |
| --- | --- | --- |
| `POST /` | create a draft (201) | `effective_from` is a date, at least 2 rule lines preferred, `rule_key` unique |
| `GET /{id}` | read a version with its lines | org-scoped |
| `POST /{id}/submit` | draft -> pending_approval | at least one line, every line passes the JSON Schema, `change_note` required, `effective_from >= submission date + 1 day` (no backdating) |
| `POST /{id}/approve` | pending_approval -> approved | needs `commission.rule.approve`; the actor must not be the submitter; freezes `content_hash`; returns the diff against the active version. An `effective_from` earlier than the active version does **not** block approval; it returns a non-blocking `warnings` entry (see below) |
| `POST /{id}/reject` | pending_approval -> rejected | reason required; the version can be copied into a fresh draft |
| `POST /{id}/withdraw` | pending_approval -> withdrawn | submitter only |
| `POST /{id}/copy-as-draft` | rejected -> new draft (201) | copies lines, increments `version_no` |

An approval whose `effective_from` is not later than the currently active
version still succeeds; the response carries a non-blocking advisory instead of
rejecting the request (the ticket does not forbid that ordering, and the overlap
is a business decision):

```json
{
  "version": {"status": "approved", "effective_from": "2026-12-11"},
  "diff_summary": {"summary": {"added": 0, "changed": 1, "removed": 0, "unchanged": 0}},
  "warnings": [
    {"code": "overlaps_active",
     "message": "approved effective_from 2026-12-11 is not later than the currently active version v1 (2026-12-20); activation will need business confirmation"}
  ],
  "audit_log_id": "..."
}
```

With `IAM_MODE=stub` the `X-Actor-Id`, `X-Org-Id`, `X-Site-Id` and
`X-Permissions` request headers stand in for the IAM service (see *Integration
points*); a missing identity is then `401`. In the default `IAM_MODE=real` no
identity provider is wired, so every authenticated endpoint is fail-closed:

```json
{"error": {"code": "iam_not_configured",
           "message": "identity provider is not configured; set IAM_MODE=stub only for local development"}}
```

`/healthz` stays available in both modes.

Example:

```bash
curl -sS -X POST "$API/api/admin/commission/versions" \
  -H "Content-Type: application/json" \
  -H "X-Actor-Id: 33333333-3333-4333-8333-333333333333" \
  -H "X-Org-Id: 11111111-1111-4111-8111-111111111111" \
  -H "X-Site-Id: 22222222-2222-4222-8222-222222222222" \
  -d '{"org_id": "...", "site_id": "...", "effective_from": "2027-01-01",
       "change_note": "raise tier-1 to 4%", "lines": [{"rule_key": "tier-1",
       "payload": {"metric": "referral_fee", "basis": "contract_amount",
                   "rate_bps": 400, "payee_role": "sales_rep"}}]}'
```

## Scheduled activation

The activation step is a plain command, so any scheduler (cron, Kubernetes
CronJob, the platform job runner) can call it every day shortly after midnight:

```
5 0 * * *  cd /srv/commission && python -m app.jobs.activate_due
```

```bash
python -m app.jobs.activate_due                 # uses the current UTC time
python -m app.jobs.activate_due --now 2027-01-01T00:05:00+00:00   # replay a date
```

It takes a row lock per due version, then in **one transaction** moves every
`approved` version whose `effective_from <= today` to `active` and closes the
previous `active` version as `superseded` with
`effective_to = new_version.effective_from`, writing one audit row per change
and notifying the sales reps in scope. It prints a JSON report:

```json
{
  "ran_at": "2027-01-06T00:05:00+00:00",
  "activated": [{"version_id": "...", "version_no": 3, "effective_from": "2027-01-06"}],
  "superseded": [{"version_id": "...", "version_no": 2, "effective_to": "2027-01-06"}],
  "skipped": []
}
```

## Tests

The suite creates (and upgrades) the schema with Alembic, then truncates the four
tables between tests. It never touches the application database:

```bash
createdb commission_rules_test
export TEST_DATABASE_URL="postgresql+psycopg://<your-account>@db.internal.example:5432/commission_rules_test"
python -m alembic upgrade head        # optional, the fixtures do it too
python -m pytest -q
```

Point `TEST_DATABASE_URL` at an empty database: the fixtures run
`alembic upgrade head` themselves and truncate the four tables between tests, so
the database can be dropped after the run.

The database tests run with the header stub (the fixture sets `IAM_MODE=stub`).
Observed on PostgreSQL 16.16:

```
...................................................                      [100%]
51 passed in 127.59s (0:02:07)
```

### Offline self-check (no database, no network)

`tests/test_offline_units.py` imports only pure modules: the content hash
(`app/hash.py`), the version diff (`app/diff.py`), JSON-Schema validation
(`app/rule_schema.py`) and the workflow transition table
(`app/services/versions.py`). It needs neither `DATABASE_URL` nor
`TEST_DATABASE_URL`, and importing it opens no connection:

```bash
python -m pytest -q tests/test_offline_units.py
```

```
......................                                                   [100%]
22 passed in 0.29s
```

Acceptance coverage:

| AC | Test | Assertion |
| --- | --- | --- |
| Submitter cannot approve their own version | `tests/test_ac1_self_approval.py::test_ac1_submitter_approving_own_version_returns_403` | `403`, message names the submitter, version stays `pending_approval`, `content_hash` still `NULL`, no approve audit row; a different approver then gets `200 approved` |
| `effective_from` on the submission day is refused | `tests/test_ac2_effective_from.py` | submit returns `422` with the earliest allowed date, version stays `draft` with `submitted_at NULL`; yesterday is also `422`; tomorrow is accepted |
| Scheduler flips statuses and closes the old window | `tests/test_ac3_scheduler_activation.py::test_ac3_due_version_is_activated_and_previous_is_superseded` | new version `active`, old version `superseded`, `old.effective_to == new.effective_from`; `test_ac3_activation_is_atomic` forces a failure after the supersede write and asserts that both versions roll back |
| Each of the four actions writes one audit row | `tests/test_ac4_audit_log.py` | one row per `submit` / `approve` / `reject` / `withdraw` for the same version, action names, actor, org/site, before/after snapshots |

The remaining tests cover permissions, invalid transitions, the diff summary,
notification fan-out, JSON-Schema rejection, duplicate rule keys and missing
identity headers.

## Demo

```bash
export DATABASE_URL="postgresql+psycopg://<your-account>@db.internal.example:5432/commission_rules"
export IAM_MODE=stub          # the demo uses the header identity stub
python -m scripts.demo
```

The demo truncates the four tables (use a scratch database) and prints a full
run: a backdated submit rejected with `422`, `403` for self-approval, an approval
with its diff and content hash, the activation job, the superseded window, the
audit trail and the notifications.

```
=== 3. submitter approves their own version (AC1) ===
{
  "http_status": 403,
  "body": {"error": {"code": "forbidden",
                     "message": "the submitter cannot approve the rule version they submitted"}}
}

=== 7. v2 activated, v1 superseded (AC3) ===
{
  "ran_at": "2027-01-06T00:05:00+00:00",
  "activated": [{"version_no": 3, "effective_from": "2027-01-06"}],
  "superseded": [{"version_no": 2, "effective_to": "2027-01-06"}]
}
```

## Integration points (stubs in this repository)

The ticket depends on two platform services that are not part of this
repository. Both are isolated behind a small module so the swap is local:

| Stub | File | Replace with |
| --- | --- | --- |
| Identity & permissions | `app/integrations/iam.py` | S2-IAM: validate the bearer token, derive `actor_id` / `org_id` / `site_id` / permission set. The header stub only runs when `IAM_MODE=stub`; the default `real` mode fails closed with `503 iam_not_configured`, so a deployment cannot accidentally trust client-supplied headers. The permission checked here is `commission.rule.approve`. |
| Audit log | `app/audit.py` | S2-AUDIT ingest API: the row shape (`category=config_change`, `entity_type=commission_rule_version`, actor, before/after) is already the payload to forward. |
| Notifications | `app/notify.py` | platform in-app notification service; the `notification` table is a local outbox. |
| Sales-rep scope | `app/integrations/iam.py` (`resolve_scope_members`) | the org directory: who the rule applies to. |

Because every hook writes inside the business transaction, replacing a stub
with a remote call needs an outbox or `after-commit` dispatch to keep the
same guarantee (see *Known gaps*).

## Design notes

- `content_hash` is the SHA-256 of the canonical JSON of the lines sorted by
  `rule_key`; it is computed and frozen at approval, so the approved content
  cannot drift afterwards.
- The approval response carries a diff against the currently active version
  (added / removed / changed / unchanged, plus a one-line summary).
- Approval is deliberately not blocked when `effective_from` precedes the
  active version's date: the ticket does not require that ordering, so the API
  approves and returns the `overlaps_active` warning for a human to confirm.
  The activation job still skips a due version when an active one already starts
  on or after it, so two versions cannot silently claim the same window.
- Version numbers are allocated under a PostgreSQL advisory lock on `org_id`,
  so concurrent drafts cannot collide.
- Rule payloads are validated with JSON Schema (`app/data/rule_line.schema.json`),
  `additionalProperties: false`, so typos are rejected instead of silently
  stored.

## Known gaps

- No authentication middleware is bundled: identity comes from S2-IAM. The
  header stub exists only for local development and tests, is opt-in via
  `IAM_MODE=stub`, and the default `IAM_MODE=real` rejects every authenticated
  request with `503 iam_not_configured` until a real provider is wired.
- The activation job is a CLI command, not an in-process scheduler; it is
  idempotent and safe to re-run, and the deployment must add the cron entry.
- `notification` and `audit_log` are local tables; the platform services are
  not called yet. A remote call would need an outbox to preserve atomicity.
- Timezone of the business is fixed to UTC; a per-org timezone would change
  the `00:05` cut-off and the "submission day" comparison.
- Rule payload semantics (how `rate_bps` combines with `basis`) live in the
  consuming commission engine, not here.
- No UI, no pagination on the list endpoints (only single-version reads).

All data in tests, fixtures and this README is fictional.