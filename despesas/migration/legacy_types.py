"""Type codes used by older workbook years."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

# Confirmed renames, applied silently. The original code is kept on the movement.
LEGACY_TYPE_MAP: Mapping[str, str] = MappingProxyType({"vbc": "rbc", "vcr": "rcr", "rdp": "dp"})
# Proposed only: "if" follows the old product label "Férias". Needs the user's confirmation.
PROPOSED_TYPE_MAP: Mapping[str, str] = MappingProxyType({"if": "fe"})
