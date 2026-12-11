"""Ring identity groups: union-find over ring_replaced links (spec §3.2)."""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from .models import RingReplaced


class RingGroups:
    def __init__(self, swaps: Iterable[RingReplaced]):
        parent: dict[str, str] = {}

        def find(r: str) -> str:
            parent.setdefault(r, r)
            while parent[r] != r:
                parent[r] = parent[parent[r]]
                r = parent[r]
            return r

        for s in swaps:
            parent[find(s.old_ring)] = find(s.new_ring)
        members: dict[str, list[str]] = defaultdict(list)
        for r in list(parent):
            members[find(r)].append(r)
        # Canonical group id = smallest ring, so it does not depend on input order.
        self._id = {r: min(ms) for ms in members.values() for r in ms}
        self._members = {min(ms): tuple(sorted(ms)) for ms in members.values()}

    def group(self, ring: str) -> str:
        """Group id of a ring (a ring never swapped is its own group)."""
        return self._id.get(ring, ring)

    def rings(self, group: str) -> tuple[str, ...]:
        """All known rings of a group, sorted."""
        return self._members.get(group, (group,))
