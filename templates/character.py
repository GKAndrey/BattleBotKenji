from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Character:
    name: str
    hp: int = 10
    defense: int = 0
    g_effects: dict[str, int] = field(default_factory=dict)
    b_effects: dict[str, int] = field(default_factory=dict)
    abilities: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Character name cannot be empty")
        if self.hp <= 0:
            raise ValueError("Character HP must be greater than zero")

    def b_effects_check(self) -> None:
        if self.b_effects:
            if "fire" in self.b_effects:
                if self.b_effects["fire"] > 0:
                    self.hp -= 1
                else:
                    self.hp -= 2
                self.b_effects["fire"] -= 1
            expired_effects = [effect for effect, duration in self.b_effects.items() if duration <= 0]
            for effect in expired_effects:
                del self.b_effects[effect]

    def g_effects_check(self) -> None:
        if self.g_effects:
            if "heal" in self.g_effects:
                if self.g_effects["heal"]:
                    self.hp += 1
                self.g_effects["heal"] -= 1
            expired_effects = [effect for effect, duration in self.g_effects.items() if duration <= 0]
            for effect in expired_effects:
                del self.g_effects[effect]

    def check(self) -> None:
        for key in self.abilities.keys():
            if self.abilities[key] > 0:
                self.abilities[key] -= 1