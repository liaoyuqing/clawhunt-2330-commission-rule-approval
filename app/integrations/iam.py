"""S2-IAM adapter (fail closed by default).

S2-IAM owns identities, roles and data scopes. It is not part of this
repository, so the module has two modes selected by the read-only environment
variable ``IAM_MODE``:

  IAM_MODE=real  (default)  no identity provider is configured yet, so every
                            authenticated request is rejected with 503
                            iam_not_configured and a single WARN log line.
  IAM_MODE=stub             the request headers below are trusted; only for
                            local development and the test suite.

The stub headers are:

  X-Actor-Id      UUID of the acting user
  X-Org-Id        UUID of the organisation scope
  X-Site-Id       UUID of the site scope
  X-Permissions   comma separated permission codes, e.g. commission.rule.approve

Integration point: replace ``current_actor`` with the signed session decoder
and ``resolve_scope_members`` with the IAM data-scope query. The rest of the
service only depends on ``Actor`` and ``has_permission``.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass

from fastapi import Header

from app.errors import Forbidden, ServiceUnavailable, Unauthorized

logger = logging.getLogger(__name__)

APPROVE_PERMISSION = "commission.rule.approve"

MODE_ENV = "IAM_MODE"
MODE_REAL = "real"
MODE_STUB = "stub"

SCOPE_MEMBERS_ENV = "IAM_STUB_SCOPE_MEMBERS"

_stub_notice_emitted = False


def iam_mode() -> str:
    """Return the configured mode; anything other than stub counts as real."""
    mode = os.environ.get(MODE_ENV, MODE_REAL).strip().lower()
    return MODE_STUB if mode == MODE_STUB else MODE_REAL


@dataclass(frozen=True)
class Actor:
    actor_id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    permissions: frozenset[str]


_SCOPE_MEMBERS: dict[tuple[uuid.UUID, uuid.UUID], tuple[uuid.UUID, ...]] = {}


def _parse_uuid(raw: str | None, header: str) -> uuid.UUID:
    if not raw:
        raise Unauthorized(f"missing identity header {header}")
    try:
        return uuid.UUID(raw)
    except (TypeError, ValueError) as exc:
        raise Unauthorized(f"header {header} must be a UUID") from exc


def current_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_permissions: str | None = Header(default=None, alias="X-Permissions"),
) -> Actor:
    global _stub_notice_emitted
    if iam_mode() != MODE_STUB:
        if not _stub_notice_emitted:
            logger.warning(
                "%s is not 'stub' and no identity provider is configured: "
                "rejecting authenticated requests with 503 iam_not_configured",
                MODE_ENV,
            )
            _stub_notice_emitted = True
        raise ServiceUnavailable(
            "identity provider is not configured; set IAM_MODE=stub only for local development"
        )

    permissions = frozenset(
        item.strip() for item in (x_permissions or "").split(",") if item.strip()
    )
    return Actor(
        actor_id=_parse_uuid(x_actor_id, "X-Actor-Id"),
        org_id=_parse_uuid(x_org_id, "X-Org-Id"),
        site_id=_parse_uuid(x_site_id, "X-Site-Id"),
        permissions=permissions,
    )


def has_permission(actor: Actor, permission: str) -> bool:
    return permission in actor.permissions


def require_permission(actor: Actor, permission: str) -> None:
    if not has_permission(actor, permission):
        raise Forbidden(f"permission {permission} is required")


def register_scope_members(
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    member_ids: list[uuid.UUID],
) -> None:
    """Test/demo hook standing in for the IAM data-scope lookup."""
    _SCOPE_MEMBERS[(org_id, site_id)] = tuple(member_ids)


def reset_scope_members() -> None:
    _SCOPE_MEMBERS.clear()


def resolve_scope_members(org_id: uuid.UUID, site_id: uuid.UUID) -> list[uuid.UUID]:
    registered = _SCOPE_MEMBERS.get((org_id, site_id))
    if registered is not None:
        return list(registered)
    raw = os.environ.get(SCOPE_MEMBERS_ENV, "")
    return [uuid.UUID(item.strip()) for item in raw.split(",") if item.strip()]
