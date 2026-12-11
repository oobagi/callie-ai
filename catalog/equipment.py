"""Presentation of required equipment on recipe, plan, and prep pages."""

from dataclasses import dataclass

from catalog.models import Equipment


@dataclass(frozen=True)
class EquipmentTile:
    equipment: Equipment
    owned: bool

    @property
    def missing(self):
        return not self.owned
