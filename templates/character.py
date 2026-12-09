from __future__ import annotations

from dataclasses import dataclass, field

bufs = [
    # Эффекты, прямо указанные в способностях персонажей
    "spike2",
    "regen",
    "buff_atak_1",
    "buff_atak_3",
    "def_idnor2",
]
debufs = [
    # Эффекты, прямо указанные в способностях персонажей
    "burn3",
    "weakness2",
]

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

    def ability_check(self):
        p = []
        for ability_name in self.abilities:
            p.append(self.abilities[ability_name] == 0)
        return all(p)

    def atack(self, target, damage:int, def_idnor:int = 0) -> bool:
        if self.b_effects["weakness2"]:
            damage -= 2
            self.b_effects["weakness2"] -= 1
            if self.b_effects["weakness2"] <= 0:
                del self.b_effects["weakness2"]

            
        if self.b_effects["buff_atak_1"]:
            damage += 1
            self.b_effects["buff_atak_1"] -= 1
            if self.b_effects["buff_atak_1"] <= 0:
                del self.b_effects["buff_atak_1"]

        if self.b_effects["buff_atak_3"]:
            damage += 3
            self.b_effects["buff_atak_3"] -= 1
            if self.b_effects["buff_atak_3"] <= 0:
                del self.b_effects["buff_atak_3"]    


        if damage <= 0:
            return False


        if target.defense:
            if def_idnor:
                target.hp -= damage
                return True
            else:
                return False
        else:
            target.hp -= damage
            return True

    def defense_check(self, count_def: int) -> None:
        if self.defense < count_def:
            self.defense = count_def
            return True
        return False

    def b_effects_check(self) -> None:
        if self.b_effects:
            if "burn3" in self.b_effects:
                if self.b_effects["burn3"] > 0:
                    self.hp -= 1
                else:
                    self.hp -= 2
                self.b_effects["burn3"] -= 1
            expired_effects = [effect for effect, duration in self.b_effects.items() if duration <= 0]
            for effect in expired_effects:
                del self.b_effects[effect]
        return True

    def g_effects_check(self) -> None:
        if self.g_effects:
            if "heal" in self.g_effects:
                if self.g_effects["heal"]:
                    self.hp += 1
                self.g_effects["heal"] -= 1
                
            if "regen" in self.g_effects:
                if self.g_effects["regen"]:
                    self.hp += 1
                self.g_effects["regen"] -= 1
            expired_effects = [effect for effect, duration in self.g_effects.items() if duration <= 0]
            for effect in expired_effects:
                del self.g_effects[effect]

    def check(self) -> None:
        for key in self.abilities.keys():
            if self.abilities[key] > 0:
                self.abilities[key] -= 1

    def ultimate_check(self) -> None:
        if self.abilities["Ultimate"] == 0:
            self.abilities["Ultimate"] = -1
            return True
        return False