from __future__ import annotations

from dataclasses import dataclass, field

bufs = [
    # Эффекты, прямо указанные в способностях персонажей
    "spike2",
    "regen",
    "buff_atak_1",
    "buff_atak_3",
    "def_idnor2",
    "heal1",
]
debufs = [
    # Эффекты, прямо указанные в способностях персонажей
    "burn3",
    "weakness2",
    "bleed2",
]
damage_over_time = {
    # Урон наносится по одному значению за ход, начиная с первого тика.
    "burn3": (1, 1, 2),
    "bleed2": (2, 2, 2, 2),
}
damage_over_time_labels = {
    "burn3": "огня",
    "bleed2": "кровотечения",
}
effect_labels = {
    "burn3": "Огонь",
    "bleed2": "Кровотечение",
    "spike2": "Шипы",
    "regen": "Регенерация",
    "heal1": "Кровавая луна",
    "buff_atak_1": "Бонус атаки +1",
    "buff_atak_3": "Бонус атаки +3",
    "weakness2": "Ослабление атаки -2",
    "def_idnor2": "Пробивание защиты",
    "heal": "Лечение",
}
healing_effect_labels = {
    "heal": "Лечение",
    "heal1": "Кровавая луна",
    "regen": "Регенерация",
}

@dataclass
class Character:
    name: str
    hp: int = 10
    defense: int = 0
    g_effects: dict[str, int] = field(default_factory=dict)
    b_effects: dict[str, int] = field(default_factory=dict)
    abilities: dict[str, int] = field(default_factory=dict)
    max_hp: int = field(init=False)

    def __post_init__(self) -> None:
        self.hp = int(self.hp)
        if not self.name.strip():
            raise ValueError("Character name cannot be empty")
        if self.hp <= 0:
            raise ValueError("Character HP must be greater than zero")
        self.max_hp = self.hp

    def ability_check(self):
        p = []
        for ability_name in self.abilities:
            p.append(self.abilities[ability_name] == 0)
        return all(p)

    def attack_damage(self, damage: int, target: Character | None = None) -> int:
        """Apply one-shot attack modifiers and consume their character effects."""
        if target is not None:
            damage -= 2 if self._consume_effect(target.b_effects, "weakness2") else 0
        damage += self._consume_effect(self.b_effects, "buff_atak_1")
        damage += 3 * self._consume_effect(self.b_effects, "buff_atak_3")
        damage += self._consume_effect(self.g_effects, "buff_atak_1")
        damage += 3 * self._consume_effect(self.g_effects, "buff_atak_3")
        return max(0, damage)

    def clear_attack_buffs(self) -> None:
        for effects in (self.b_effects, self.g_effects):
            effects.pop("buff_atak_1", None)
            effects.pop("buff_atak_3", None)

    def apply_attack_bonus(self, amount: int) -> None:
        effects = self.b_effects if amount == 3 else self.g_effects
        key = "buff_atak_3" if amount == 3 else "buff_atak_1"
        effects[key] = 1

    def apply_weakness(self, duration: int = 1) -> None:
        self.b_effects["weakness2"] = duration

    def is_weakened(self) -> bool:
        return self.b_effects.get("weakness2", 0) > 0

    def apply_burning(self) -> int:
        """Apply Hades's burn: 1 immediate damage, then scheduled future ticks."""
        self.b_effects["burn3"] = len(damage_over_time["burn3"])
        return 1

    def apply_regeneration(self, ticks: int) -> None:
        self.g_effects["regen"] = ticks

    def apply_spikes(self, ticks: int) -> None:
        self.g_effects["spike2"] = ticks

    def has_spikes(self) -> bool:
        return self.g_effects.get("spike2", 0) > 0

    def consume_spikes(self) -> bool:
        if not self.has_spikes():
            return False
        self.g_effects.pop("spike2", None)
        return True

    def b_effects_check(self) -> dict[str, int]:
        """Process harmful start-of-target-turn effects such as burn or poison."""
        damage: dict[str, int] = {}
        for effect, schedule in damage_over_time.items():
            remaining = self.b_effects.get(effect, 0)
            if remaining > 0:
                tick_index = len(schedule) - remaining
                if 0 <= tick_index < len(schedule):
                    damage[effect] = schedule[tick_index]
                self.b_effects[effect] = remaining - 1
        self._remove_expired_effects(self.b_effects)
        return damage

    def g_effects_check(self, *, affected_target_turn: bool = False) -> dict[str, int]:
        """Process owner-turn healing and effects tied to the target's next turn."""
        healed: dict[str, int] = {}
        effects_to_check = ("heal1",) if affected_target_turn else ("heal", "regen")
        for effect in effects_to_check:
            duration = self.g_effects.get(effect, 0)
            if duration > 0:
                before = self.hp
                self.hp = min(self.max_hp, self.hp + 1)
                healed[effect] = self.hp - before
                self.g_effects[effect] = duration - 1
        self._remove_expired_effects(self.g_effects)
        return healed

    @staticmethod
    def _remove_expired_effects(effects: dict[str, int]) -> None:
        for effect, duration in tuple(effects.items()):
            if duration <= 0:
                del effects[effect]

    def atack(self, target, damage: int, def_idnor: int = 0) -> bool:
        damage = self.attack_damage(damage, target)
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

    def defense_check(self, count_def: int) -> bool:
        # Defense is a countdown: requested protected turns plus this action's end step.
        defense_duration = count_def + 1
        if self.defense < defense_duration:
            self.defense = defense_duration
            return True
        return False

    @staticmethod
    def _consume_effect(effects: dict[str, int], name: str) -> int:
        value = effects.get(name, 0)
        if value:
            effects[name] = value - 1
            if effects[name] <= 0:
                del effects[name]
        return value

    def check(self) -> None:
        for key in self.abilities.keys():
            if self.abilities[key] > 0:
                self.abilities[key] -= 1

    def ultimate_check(self) -> None:
        if self.abilities["Ultimate"] == 0:
            self.abilities["Ultimate"] = -1
            return True
        return False
