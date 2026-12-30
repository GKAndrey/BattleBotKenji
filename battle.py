"""Battle orchestration around the authored Character implementations.

HP, ability effects, damage, healing, and ability cooldowns are delegated to
templates.character and persons/*.py. This module owns only match order,
initiative, persistence snapshots, and non-character battle rules.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Callable

from persons.hades import Hades
from persons.lutius import Lutius
from persons.morana import Morana
from persons.nokturt import Nokturt
from persons.vivian import Vivian
from templates.character import Character

RULES_VERSION = "3.8"

CHARACTER_TYPES: dict[str, type[Character]] = {
    "vivian": Vivian,
    "lutius": Lutius,
    "hades": Hades,
    "nokturt": Nokturt,
    "morana": Morana,
}
CHARACTER_NAMES = {
    "vivian": "Вивиан",
    "lutius": "Люциус",
    "hades": "Хадес",
    "nokturt": "Ноктюрн",
    "morana": "Морана",
}
ACTION_LABELS = {
    "vivian": [("shield", "🛡️ Щит"), ("sword", "⚔️ Атака мечом"), ("dodge", "💨 Уворот"), ("ultimate", "✨ Ульта")],
    "lutius": [("shoulder", "🛡️ Плечо"), ("sword", "⚔️ Атака мечом"), ("shot", "🏹 Выстрел"), ("ultimate", "✨ Ульта")],
    "hades": [("shot", "🏹 Выстрел"), ("weapon", "⚔️ Атака оружием"), ("helmet", "🪖 Шлем"), ("ultimate", "✨ Ульта")],
    "nokturt": [("sacrifice", "🩸 Жертвенная рука"), ("sword", "⚔️ Атака мечом"), ("dodge", "💨 Уворот")],
    "morana": [("bite", "🩸 Укус"), ("grip", "🩸 Кровавая хватка"), ("dodge", "🌫️ Туман"), ("ultimate", "🌕 Ульта")],
}
ABILITY_KEYS = {
    "vivian": {"shield": "Щит", "sword": "Атака мечом", "dodge": "Уворот", "ultimate": "Ultimate"},
    "lutius": {"shoulder": "Плечо", "sword": "Атака мечом", "shot": "Выстрел", "ultimate": "Ultimate"},
    "hades": {"shot": "Выстрел", "weapon": "Атака оружием", "helmet": "Шлем", "ultimate": "Ultimate"},
    "nokturt": {"sacrifice": "Жертвенная рука", "sword": "Атака мечом", "dodge": "Уворот"},
    "morana": {"bite": "Укус", "grip": "Кровавая хватка", "dodge": "Туман", "ultimate": "Ultimate"},
}
ABILITY_METHODS = {
    "vivian": {"shield": "ability_1", "sword": "ability_2", "dodge": "ability_3", "ultimate": "ultimate"},
    "lutius": {"shoulder": "ability_1", "sword": "ability_2", "shot": "ability_3", "ultimate": "ultimate"},
    "hades": {"shot": "ability_1", "weapon": "ability_2", "helmet": "ability_3", "ultimate": "ultimate"},
    "nokturt": {"sacrifice": "ability_1", "sword": "ability_2", "dodge": "ability_3"},
    "morana": {"bite": "ability_1", "grip": "ability_2", "dodge": "ability_3", "ultimate": "ultimate"},
}
ATTACK_ACTIONS = {"sword", "weapon", "shot", "bite", "grip", "ultimate"}


@dataclass
class Fighter:
    code: str
    character: Character
    initiative: int = 10  # half-points: 10 means 5.0 OI
    last_ability: str | None = None
    used_overcome: bool = False
    rune: str | None = None
    spikes_round: int | None = None

    @classmethod
    def create(cls, code: str) -> "Fighter":
        character_type = CHARACTER_TYPES.get(code)
        if character_type is None:
            raise ValueError(f"Неизвестный персонаж: {code}")
        return cls(code, character_type())

    @property
    def name(self) -> str:
        return CHARACTER_NAMES[self.code]

    @property
    def hp(self) -> int:
        return self.character.hp

    @property
    def max_hp(self) -> int:
        return self.character.max_hp


@dataclass
class Battle:
    fighters: list[Fighter]
    first_index: int = 0
    round_no: int = 1
    finished: bool = False
    winner: int | None = None
    pending: list[tuple[int, str, str | None]] = field(default_factory=list)
    history: list[str] = field(default_factory=list)
    rng: Any = field(default_factory=secrets.SystemRandom, repr=False)

    @classmethod
    def create(cls, first_code: str, second_code: str, first_index: int = 0) -> "Battle":
        if first_code == second_code:
            raise ValueError("В бою должны быть разные персонажи.")
        return cls([Fighter.create(first_code), Fighter.create(second_code)], first_index)

    @classmethod
    def restore(cls, state: dict[str, Any]) -> "Battle":
        fighters: list[Fighter] = []
        for item in state["fighters"]:
            fighter = Fighter.create(str(item["code"]))
            character_state = item["character"]
            fighter.character.hp = int(character_state["hp"])
            fighter.character.defense = int(character_state["defense"])
            fighter.character.g_effects = dict(character_state["g_effects"])
            fighter.character.b_effects = dict(character_state["b_effects"])
            fighter.character.abilities = dict(character_state["abilities"])
            if fighter.code == "nokturt":
                fighter.character.dodge_count = int(character_state.get("dodge_count", 0))
                fighter.character.death_shadow_used = bool(character_state.get("death_shadow_used", False))
            fighter.initiative = int(item.get("initiative", 10))
            fighter.last_ability = item.get("last_ability")
            fighter.used_overcome = bool(item.get("used_overcome", False))
            fighter.rune = item.get("rune")
            fighter.spikes_round = item.get("spikes_round")
            fighters.append(fighter)
        return cls(
            fighters=fighters,
            first_index=int(state.get("first_index", 0)),
            round_no=int(state.get("round", 1)),
            finished=bool(state.get("finished", False)),
            winner=state.get("winner"),
            pending=[(int(p), str(a), r) for p, a, r in state.get("pending", [])],
            history=list(state.get("history", [])),
        )

    def declaration_order(self) -> list[int]:
        left, right = self.fighters
        if left.initiative == right.initiative:
            first = self.first_index
        else:
            first = 0 if left.initiative > right.initiative else 1
        return [first, 1 - first]

    def actions_for(self, player: int) -> list[tuple[str, str]]:
        fighter = self.fighters[player]
        available = []
        for action, label in ACTION_LABELS[fighter.code]:
            key = ABILITY_KEYS[fighter.code][action]
            if fighter.character.abilities.get(key, 0) == 0:
                available.append((action, label))
        return available

    def submit(self, player: int, action: str, rune: str | None = None) -> list[str]:
        if self.finished:
            raise ValueError("Бой уже завершён.")
        if len(self.pending) >= 2:
            raise ValueError("Раунд уже разрешается.")
        order = self.declaration_order()
        if player != order[len(self.pending)]:
            raise ValueError("Сейчас выбирает соперник.")
        if action not in {code for code, _ in self.actions_for(player)}:
            raise ValueError("Это действие сейчас недоступно.")
        fighter = self.fighters[player]
        if rune and fighter.rune != rune:
            raise ValueError("Эта руна больше недоступна.")
        self.pending.append((player, action, rune))
        if len(self.pending) == 1:
            return [f"{fighter.name} объявляет действие: {self.action_label(fighter.code, action)}."]
        return self._resolve_round()

    @staticmethod
    def action_label(code: str, action: str) -> str:
        return next((label for item, label in ACTION_LABELS[code] if item == action), action)

    def _resolve_round(self) -> list[str]:
        events = [
            f"{self.fighters[player].name} объявляет: {self.action_label(self.fighters[player].code, action)}."
            for player, action, _ in self.pending
        ]
        order = [player for player, _, _ in self.pending]
        for fighter in self.fighters:
            fighter.initiative = min(20, fighter.initiative + 1)

        for player, action, rune in self.pending:
            self._start_turn(player, events)
            self._apply_action(player, action, rune, events)
            self._try_find_rune(player, rune, events)
            self._tick_defenses()

        for player in range(2):
            self._check_death(player, events)
        for fighter in self.fighters:
            if fighter.spikes_round == self.round_no:
                fighter.character.consume_spikes()
                fighter.spikes_round = None

        if not self.finished:
            self.round_no += 1
            self.first_index = order[0]
        self.pending.clear()
        self.history.extend(events)
        return events

    def _start_turn(self, player: int, events: list[str]) -> None:
        actor = self.fighters[player]
        opponent = self.fighters[1 - player]
        harmful = actor.character.b_effects_check()
        for effect, amount in harmful.items():
            self._apply_damage(actor, amount, events, effect)
        healed = actor.character.g_effects_check()
        self._log_healing(actor, healed, events)
        opponent_healed = opponent.character.g_effects_check(affected_target_turn=True)
        self._log_healing(opponent, opponent_healed, events)

    def _apply_action(self, player: int, action: str, rune: str | None, events: list[str]) -> None:
        actor = self.fighters[player]
        target = self.fighters[1 - player]
        actor.last_ability = action
        if action == "sacrifice":
            actor.initiative -= 2
        elif action in {"shield", "dodge", "shoulder", "helmet"}:
            actor.initiative = min(20, actor.initiative + 2)
        elif action in ATTACK_ACTIONS:
            actor.initiative -= 4
        if actor.initiative <= -8:
            actor.initiative = 10
            events.append(f"{actor.name} пропускает ход и восстанавливает ОИ до 5.")
            actor.character.check()
            return

        method_name = ABILITY_METHODS[actor.code][action]
        method: Callable[..., Any] = getattr(actor.character, method_name)
        is_attack = action in ATTACK_ACTIONS and (action != "ultimate" or actor.code == "hades")
        if rune == "fury" and is_attack and action != "ultimate":
            actor.character.apply_attack_bonus(1)

        actor_hp_before = actor.character.hp
        target_hp_before = target.character.hp
        bypass = action == "shot" or (
            actor.code == "lutius" and target.character.b_effects.get("def_idnor2", 0) > 0
        )
        target_defense = target.character.defense
        if bypass:
            target.character.defense = 0
        try:
            no_target = (
                (actor.code == "vivian" and action in {"shield", "dodge", "ultimate"})
                or (actor.code == "lutius" and action == "shoulder")
                or (actor.code == "nokturt" and action == "dodge")
            )
            if no_target:
                result = method()
            else:
                result = method(target.character)
        finally:
            target.character.defense = target_defense

        if action == "ultimate" and actor.code == "hades" and isinstance(result, int) and not isinstance(result, bool):
            bonus = 1 if rune == "fury" else 0
            if bonus:
                target.character.hp -= bonus
        self._clamp_hp(actor)
        self._clamp_hp(target)
        if actor.code == "vivian" and action == "shield" and actor.character.has_spikes():
            actor.spikes_round = self.round_no
        self._log_hp_change(actor, actor_hp_before, events, result)
        self._log_hp_change(target, target_hp_before, events, result)

        if action in ATTACK_ACTIONS and target.code == "vivian":
            if target.spikes_round == self.round_no and target.character.consume_spikes():
                target.spikes_round = None
                before = actor.character.hp
                actor.character.hp -= 1
                self._resolve_survival(actor, events)
                self._log_direct_hp(actor, before, events, "Шипы Вивиан")

        if actor.code == "lutius" and action != "ultimate":
            remaining = target.character.b_effects.get("def_idnor2", 0)
            if remaining > 0:
                if remaining == 1:
                    target.character.b_effects.pop("def_idnor2", None)
                else:
                    target.character.b_effects["def_idnor2"] = remaining - 1

        self._resolve_survival(actor, events)
        self._resolve_survival(target, events)
        actor.character.check()
        if rune:
            self._activate_rune(actor, target, rune, action, events)

    def _activate_rune(self, actor: Fighter, target: Fighter, rune: str, action: str, events: list[str]) -> None:
        actor.rune = None
        if rune == "impetus":
            actor.initiative = min(20, actor.initiative + 4)
            events.append(f"{actor.name} активирует Руну Импетуса: +2 ОИ.")
        elif rune == "blood":
            before = actor.character.hp
            actor.character.hp = min(actor.character.max_hp, actor.character.hp + 1)
            actor.character.g_effects["heal1"] = actor.character.g_effects.get("heal1", 0) + 1
            self._log_direct_hp(actor, before, events, "Руна Крови")
        elif rune == "sabotage":
            key = ABILITY_KEYS[target.code].get(target.last_ability or "")
            if key and target.character.abilities.get(key, 0) > 0:
                target.character.abilities[key] += 1
                events.append("Руна Саботажа увеличивает КД последней способности врага на ход.")
            else:
                events.append("Руна Саботажа не нашла способность на КД.")
        elif rune == "fury" and not (
            action in ATTACK_ACTIONS and (action != "ultimate" or actor.code == "hades")
        ):
            events.append("Руна Ярости сгорела без атаки.")

    def _try_find_rune(self, player: int, used_rune: str | None, events: list[str]) -> None:
        fighter = self.fighters[player]
        if used_rune is not None or fighter.rune is not None:
            return
        if self.rng.randint(1, 100) <= 15:
            fighter.rune = self.rng.choice(["impetus", "blood", "sabotage", "fury"])
            labels = {"impetus": "Импетуса", "blood": "Крови", "sabotage": "Саботажа", "fury": "Ярости"}
            events.append(f"{fighter.name} нашёл Руну {labels[fighter.rune]}.")

    def _apply_damage(self, fighter: Fighter, amount: int, events: list[str], source: str) -> None:
        before = fighter.character.hp
        fighter.character.hp -= amount
        self._resolve_survival(fighter, events)
        self._log_direct_hp(fighter, before, events, source)

    def _resolve_survival(self, fighter: Fighter, events: list[str]) -> None:
        if fighter.character.hp > 0:
            return
        if fighter.code == "nokturt" and fighter.character.passive():
            fighter.initiative = min(20, fighter.initiative + 2)
            events.append(f"Тень смерти спасает Ноктюрна: {fighter.character.hp} HP.")
            return
        if fighter.used_overcome:
            return
        if self.rng.randint(1, 100) <= 12:
            fighter.used_overcome = True
            fighter.character.hp = 1
            fighter.initiative = max(fighter.initiative, 8)
            events.append(f"Превозмогание срабатывает: {fighter.name} остаётся с 1 HP.")

    def _check_death(self, player: int, events: list[str]) -> None:
        if self.finished or self.fighters[player].character.hp > 0:
            return
        if self.fighters[1 - player].character.hp <= 0:
            self.finished = True
            self.winner = None
            events.append("Оба бойца повержены. Ничья.")
        else:
            self.finished = True
            self.winner = 1 - player

    def _tick_defenses(self) -> None:
        for fighter in self.fighters:
            if fighter.character.defense > 0:
                fighter.character.defense -= 1

    @staticmethod
    def _clamp_hp(fighter: Fighter) -> None:
        fighter.character.hp = min(fighter.character.max_hp, fighter.character.hp)

    @staticmethod
    def _log_healing(fighter: Fighter, values: dict[str, int], events: list[str]) -> None:
        for effect, amount in values.items():
            if amount:
                events.append(f"{fighter.name}: {effect} +{amount} HP.")

    def _log_hp_change(self, fighter: Fighter, before: int, events: list[str], result: Any) -> None:
        delta = fighter.character.hp - before
        if delta < 0:
            events.append(f"{fighter.name} теряет {-delta} HP.")
        elif delta > 0:
            events.append(f"{fighter.name} восстанавливает {delta} HP.")
        elif result is False:
            events.append(f"Действие {fighter.name} не прошло через защиту.")

    @staticmethod
    def _log_direct_hp(fighter: Fighter, before: int, events: list[str], source: str) -> None:
        delta = fighter.character.hp - before
        if delta < 0:
            events.append(f"{source}: {fighter.name} получает {-delta} урона.")
        elif delta > 0:
            events.append(f"{source}: {fighter.name} восстанавливает {delta} HP.")

    def render(self) -> str:
        rows = [f"Раунд {self.round_no}"]
        for fighter in self.fighters:
            oi = fighter.initiative / 2
            cooldowns = ", ".join(
                f"{name}: {max(0, value)}"
                for name, value in fighter.character.abilities.items()
                if value > 0
            ) or "готовы"
            rune = fighter.rune or "нет"
            rows.append(
                f"{fighter.name}: {max(0, fighter.hp)}/{fighter.max_hp} HP · "
                f"ОИ {oi:g} · КД {cooldowns} · руна {rune}"
            )
        return "\n".join(rows)

    def snapshot(self) -> dict[str, Any]:
        fighter_states = []
        for fighter in self.fighters:
            character = fighter.character
            character_state = {
                "hp": character.hp,
                "defense": character.defense,
                "g_effects": dict(character.g_effects),
                "b_effects": dict(character.b_effects),
                "abilities": dict(character.abilities),
            }
            if fighter.code == "nokturt":
                character_state["dodge_count"] = character.dodge_count
                character_state["death_shadow_used"] = character.death_shadow_used
            fighter_states.append({
                "code": fighter.code,
                "character": character_state,
                "initiative": fighter.initiative,
                "last_ability": fighter.last_ability,
                "used_overcome": fighter.used_overcome,
                "rune": fighter.rune,
                "spikes_round": fighter.spikes_round,
            })
        return {
            "round": self.round_no,
            "first_index": self.first_index,
            "finished": self.finished,
            "winner": self.winner,
            "pending": [list(item) for item in self.pending],
            "history": self.history[-100:],
            "fighters": fighter_states,
        }
