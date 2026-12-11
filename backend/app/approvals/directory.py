"""Who a user is, for the approvals package (v4.19): profile, own rights, active. The auth package registers the lookup at
start-up, so approvals never reads the user tables itself (package boundaries)."""
from __future__ import annotations

from typing import Callable

_lookup: Callable[[str], dict | None] | None = None
_profiles: Callable[[], set[str]] | None = None
_users: Callable[[str], list[dict]] | None = None
_catalogue: Callable[[], tuple[set[str], list[str]]] | None = None


def register(lookup: Callable[[str], dict | None], profiles: Callable[[], set[str]],
             users: Callable[[str], list[dict]] | None = None, catalogue: Callable[[], tuple[set[str], list[str]]] | None = None):
    global _lookup, _profiles, _users, _catalogue
    _lookup, _profiles, _users, _catalogue = lookup, profiles, users, catalogue


def users(q: str = "") -> list[dict]:
    """Active users (username, full name, profile) matching q."""
    return _users(q) if _users else []


def catalogue() -> tuple[set[str], list[str]]:
    """(modules, actions) of the access rights."""
    return _catalogue() if _catalogue else (set(), [])


def user(username: str | None) -> dict | None:
    """{username, full_name, profile, rights, active} or None."""
    if not username or _lookup is None:
        return None
    return _lookup(str(username).strip())


def profiles() -> set[str]:
    return _profiles() if _profiles else set()
