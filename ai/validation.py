"""Full-draft validation (docs/ai.md#generation-pipeline, step 6). The hook is here; #29 fills
it in with firm exclusions, equipment, slots, eaters, and graph checks, plus one repair retry.

Generation calls `validate_draft` after it writes the draft and its new recipes, inside the same
transaction. Any error rolls all of it back and the run fails.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from planning.models import PlanTemplate

    from .snapshot import RequestSnapshot


@dataclass(frozen=True)
class DraftError:
    """One problem with a draft. `code` is machine-readable; `target` names what's wrong (such
    as "meal:3:dinner" or "recipe:42"); `message` is for people."""

    code: str
    target: str
    message: str


def validate_draft(draft: PlanTemplate, snapshot: RequestSnapshot) -> list[DraftError]:
    """Problems with a written draft. Empty means it passes. #29 adds the checks."""
    return []
