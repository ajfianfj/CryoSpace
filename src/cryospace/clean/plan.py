"""What the user ticked, frozen into a plan that can be handed to an elevated process."""

from __future__ import annotations

from dataclasses import dataclass

from cryospace.model import Text


@dataclass(frozen=True)
class PlanItem:
    id: str
    title: Text
    paths: tuple[str, ...]
    min_age_hours: int
    permanent: bool
