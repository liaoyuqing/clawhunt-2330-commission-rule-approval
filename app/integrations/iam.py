"""S2-IAM adapter (stub).

S2-IAM owns identities, roles and data scopes. Until that service exists this
module trusts four request headers, which keeps the approval flow testable:

  X-Actor-Id      UUID of the acting user
  X-Org-Id        UUID of the organisation scope
  X-Site-Id       UUID of the site scope
  X-Permissions   comma separated permission codes, e.g. commission.rule.approve

Integration point: replace ``current_actor`` with the signed session decoder
and ``resolve_scope_members`` with the IAM data-scope query. The rest of the
service only depends on ``Actor`` and ``has_permission``.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass

from fastapi import Header

from app.errors import Forbidden, Unauthorized

APPROVE_PERMISSION = "commission.rule.approve"

SCOPE_MEMBERS_ENV = "IAM_STUB_SCOPE_MEMBERS"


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
