from __future__ import annotations

from dataclasses import dataclass
from typing import Type

from persons.hades import Hades
from persons.lutius import Lutius
from persons.morana import Morana
from persons.nokturt import Nokturt
from persons.vivian import Vivian
from templates.character import (
    Character,
    damage_over_time_labels,
    effect_labels,
    healing_effect_labels,
)

RULES_VERSION = "3.5"
SAVE_BATTLES_TO_DB = False
CHARACTER_CLASSES: dict[str, Type[Character]] = {
    "vivian": Vivian,
    "lutius": Lutius,
    "hades": Hades,
    "nokturt": Nokturt,
    "morana": Morana,
}
CHARACTER_NAMES = {
    "vivian": "Вивиан", "lutius": "Люциус", "hades": "Хадес",
    "nokturt": "Ноктюрн", "morana": "Морана",
}
ALIASES = {
    "vivian": "vivian", "вивиан": "vivian", "lutius": "lutius", "люциус": "lutius",
    "hades": "hades", "хадес": "hades", "хэдес": "hades", "nokturt": "nokturt",
    "nocturne": "nokturt", "ноктюрн": "nokturt", "morana": "morana", "морана": "morana",
}
ACTION_ALIASES = {
    "attack": "attack", "shield": "shield", "щит": "shield", "sword": "attack", "меч": "attack",
    "атака": "attack", "выстрел": "shot", "shot": "shot", "оружие": "attack",
    "weapon": "attack", "shoulder": "shoulder", "плечо": "shoulder", "helmet": "helmet",
    "шлем": "helmet", "dodge": "dodge", "уворот": "dodge", "sacrifice": "sacrifice",
    "жертва": "sacrifice", "рука": "sacrifice", "bite": "bite", "укус": "bite",
    "grip": "grip", "хватка": "grip", "fog": "fog", "туман": "fog",
    "ult": "ultimate", "ульта": "ultimate", "ultimate": "ultimate",
}
ABILITY_SLOT = {
    ("vivian", "shield"): "Щит", ("vivian", "dodge"): "Уворот",
    ("lutius", "shoulder"): "Плечо", ("lutius", "shot"): "Выстрел",
    ("hades", "shot"): "Выстрел", ("hades", "helmet"): "Шлем",
    ("nokturt", "sacrifice"): "Жертвенная рука", ("nokturt", "dodge"): "Уворот",
    ("morana", "grip"): "Кровавая хватка", ("morana", "fog"): "Туман",
}

# Telegram action labels are kept beside the combat rules so the UI and combat
# validation use one shared description of each fighter's available actions.
CHARACTER_ACTIONS = {
    "vivian": [("shield", "🛡 Щит"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "✨ Ульта")],
    "lutius": [("shoulder", "🛡 Плечо"), ("attack", "⚔️ Меч"), ("shot", "🏹 Выстрел"), ("ultimate", "✨ Ульта")],
    "hades": [("shot", "🏹 Выстрел"), ("attack", "🗡 Оружие"), ("helmet", "⛑ Шлем"), ("ultimate", "🔥 Ульта")],
    "nokturt": [("sacrifice", "🩸 Жертвенная рука"), ("attack", "⚔️ Меч"), ("dodge", "💨 Уворот"), ("ultimate", "🌑 Тень смерти")],
    "morana": [("bite", "🩸 Укус"), ("grip", "🩸 Кровавая хватка"), ("fog", "🌫 Туман"), ("ultimate", "🌕 Кровавая луна")],
}


@dataclass
class FighterState:
    character: Character
    code: str
    max_hp: int
    used_ultimate: bool = False
    shoulder_guard: bool = False
    bonus_turns: int = 0
    bonus_created_this_action: bool = False
    unstoppable_turns: int = 0
    death_save_armed: bool = False

    @property
    def name(self) -> str:
        return CHARACTER_NAMES[self.code]

    @property
    def hp(self) -> int:
        return int(self.character.hp)

    @hp.setter
    def hp(self, value: int) -> None:
        self.character.hp = max(0, min(self.max_hp, int(value)))

    @property
    def cooldowns(self) -> dict[str, int]:
        return self.character.abilities


@dataclass
class Battle:
    fighters: list[FighterState]
    turn_index: int = 0
    round_start_index: int = 0
    turn_no: int = 1
    action_no: int = 0
    finished: bool = False
    winner: int | None = None
    result: str | None = None
    regen_includes_activation_turn: bool = False

    @classmethod
    def create(cls, first: str, second: str, *, regen_includes_activation_turn: bool = False) -> "Battle":
        codes = [normalize_character(first), normalize_character(second)]
        if codes[0] == codes[1]:
            raise ValueError("В бою должны быть два разных персонажа.")
        fighters = []
        for code in codes:
            character = CHARACTER_CLASSES[code]()
            character.hp = int(character.hp)
            max_hp = {"vivian": 8, "lutius": 12, "hades": 12, "nokturt": 8, "morana": 10}[code]
            fighters.append(FighterState(character=character, code=code, max_hp=max_hp))
            character.max_hp = max_hp
        return cls(fighters, regen_includes_activation_turn=regen_includes_activation_turn)

    @property
    def current(self) -> FighterState:
        return self.fighters[self.turn_index]

    @property
    def opponent(self) -> FighterState:
        return self.fighters[1 - self.turn_index]

    def act(self, action: str) -> list[str]:
        if self.finished:
            raise ValueError("Бой уже завершён.")
        actor, target = self.current, self.opponent
        key = normalize_action(actor.code, action)
        ability = ABILITY_SLOT.get((actor.code, key))
        if ability and actor.cooldowns.get(ability, 0) > 0:
            raise ValueError(f"Способность недоступна ещё {actor.cooldowns[ability]} ход(а).")
        if key == "ultimate" and actor.used_ultimate:
            raise ValueError("Ульта уже использована в этом бою.")

        events: list[str] = []
        self._start_turn(actor, events)
        if actor.hp <= 0:
            events.append(f"{actor.name} погибает от эффекта в начале хода.")
            self._finish_if_needed()
            if not self.finished:
                self._advance()
            return events

        actor.bonus_created_this_action = False
        self._perform(actor, target, key, events)
        self.action_no += 1
        if actor.bonus_created_this_action:
            actor.bonus_created_this_action = False
        elif actor.bonus_turns:
            actor.bonus_turns -= 1
            if not actor.bonus_turns:
                actor.character.clear_attack_buffs()
        if actor.unstoppable_turns:
            actor.unstoppable_turns -= 1
        for slot, remaining in tuple(actor.cooldowns.items()):
            if remaining > 0:
                actor.cooldowns[slot] = remaining - 1
        self._finish_if_needed()
        if not self.finished:
            self._advance()
        return events

    def _start_turn(self, fighter: FighterState, events: list[str]) -> None:
        character = fighter.character
        for effect, damage in character.b_effects_check().items():
            dealt = self._damage(fighter, damage)
            effect_name = damage_over_time_labels.get(effect, effect)
            events.append(f"{fighter.name} получает {_damage_amount(dealt)} от {effect_name}.")
            self._append_death_save(fighter, events)
        if fighter.hp > 0:
            for effect, amount in character.g_effects_check().items():
                if amount:
                    effect_name = healing_effect_labels.get(effect, effect)
                    events.append(f"{effect_name} лечит {fighter.name} на {amount} HP.")
        for source in self.fighters:
            if source is not fighter:
                for effect, amount in source.character.g_effects_check(affected_target_turn=True).items():
                    if amount:
                        effect_name = healing_effect_labels.get(effect, effect)
                        events.append(f"{effect_name} лечит {source.name} на {amount} HP.")

    def _perform(self, a: FighterState, t: FighterState, action: str, events: list[str]) -> None:
        c = a.character
        if action == "shield" and a.code == "vivian":
            hp_before = c.hp
            c.ability_1()
            c.apply_spikes(1)
            healed = c.hp - hp_before
            events.append(f"Щит: +{healed} HP, защита на два хода, шипы до следующей атаки.")
        elif action == "attack" and a.code in ("vivian", "lutius", "hades", "nokturt"):
            self._attack(a, t, 3, events)
        elif action == "shoulder" and a.code == "lutius":
            c.ability_1()
            a.shoulder_guard = True; a.bonus_turns = 1; a.bonus_created_this_action = True
            events.append("Плечо: блокирует часть ближайшей атаки и даёт +1 к следующей атаке.")
        elif action == "shot" and a.code in ("lutius", "hades"):
            self._attack(a, t, 2 if a.code == "lutius" else 3, events, pierce=True)
            c.abilities["Выстрел"] = 2 if a.code == "lutius" else 3
        elif action == "helmet" and a.code == "hades":
            c.ability_3(t.character)
            events.append("Шлем ослабит следующую атаку врага на 2.")
        elif action == "sacrifice" and a.code == "nokturt":
            c.ability_1(t.character)
            a.bonus_turns = 1; a.bonus_created_this_action = True
            events.append("Жертвенная рука: −1 HP, +3 к следующей атаке.")
        elif action == "dodge" and a.code in ("vivian", "nokturt"):
            c.ability_3()
            if a.code == "nokturt":
                a.character.dodge_count = getattr(c, "dodge_count", 0)
            events.append(f"{a.name} готовится уклониться от следующей атаки.")
        elif action == "ultimate" and a.code == "nokturt":
            c.ultimate_check(); a.used_ultimate = True; a.death_save_armed = True
            events.append("Тень смерти активирована и спасёт от смертельного урона.")
        elif action == "bite" and a.code == "morana":
            self._attack(a, t, 2, events)
        elif action == "grip" and a.code == "morana":
            self._attack(a, t, 3, events)
            healed = self._heal(a, 2)
            c.abilities["Кровавая хватка"] = 3
            events.append(f"Кровавая хватка лечит Морану на {healed} HP.")
        elif action == "fog" and a.code == "morana":
            c.ability_3(t.character)
            events.append("Морана скрывается в тумане.")
        elif action == "ultimate" and a.code == "vivian":
            c.ultimate_check(); a.used_ultimate = True
            healed = self._heal(a, 2)
            c.apply_regeneration(3 if not self.regen_includes_activation_turn else 2)
            events.append(f"Ульта Вивиан: +{healed} HP, регенерация на три тика.")
        elif action == "ultimate" and a.code == "lutius":
            c.ultimate_check(); a.used_ultimate = True; a.unstoppable_turns = 2
            events.append("Ульта Люциуса: атаки пробивают блок и уклонение на два хода.")
        elif action == "ultimate" and a.code == "hades":
            immediate_damage = c.ultimate(t.character)
            a.used_ultimate = True
            dealt = self._damage(t, int(immediate_damage or 0))
            events.append(f"{t.name} получает {_damage_amount(dealt)} от огня при активации.")
            self._append_death_save(t, events)
            events.append("Ульта Хадеса накладывает горение: затем 1, 1 и 2 урона в следующие ходы.")
        elif action == "ultimate" and a.code == "morana":
            c.ultimate(t.character); a.used_ultimate = True
            events.append("Кровотечение и лечение от Кровавой луны начнутся в начале следующего хода противника.")
        else:
            raise ValueError(f"Действие «{action}» недоступно персонажу {a.name}.")

    def _attack(self, a: FighterState, t: FighterState, base: int, events: list[str], *, pierce: bool = False) -> None:
        was_weakened = t.character.is_weakened()
        damage = a.character.attack_damage(base, t.character)
        if was_weakened:
            events.append("Шлем ослабляет атаку на 2.")
        unstoppable = a.unstoppable_turns > 0
        bypass = pierce or unstoppable
        if t.code == "lutius" and t.shoulder_guard:
            damage = max(0, damage - damage // 2); t.shoulder_guard = False
            events.append("Плечо блокирует половину урона (округление вниз).")
        if not bypass and t.character.defense:
            damage = 0
            events.append(f"Защита {t.name} полностью блокирует атаку.")
        elif bypass and t.character.defense and t.code == "morana":
            t.bonus_turns = 1
            t.character.apply_attack_bonus(1)
            events.append("Туман пробит: Морана получает +1 к следующей атаке.")
        actual = self._damage(t, damage)
        events.append(f"{a.name} наносит {t.name} {_damage_amount(actual)}.")
        if t.character.consume_spikes():
            reflected = self._damage(a, 1)
            events.append(f"{a.name} получает {_damage_amount(reflected)} от шипов.")
        if a.bonus_turns:
            a.bonus_turns = 0
            a.character.clear_attack_buffs()
        self._append_death_save(t, events)

    @staticmethod
    def _append_death_save(fighter: FighterState, events: list[str]) -> None:
        if fighter.hp == 0 and fighter.code == "nokturt" and fighter.death_save_armed:
            fighter.hp = min(3, 1 + getattr(fighter.character, "dodge_count", 0))
            fighter.death_save_armed = False
            events.append(f"Тень смерти спасает Ноктюрна: остаётся {fighter.hp} HP.")

    @staticmethod
    def _damage(fighter: FighterState, amount: int) -> int:
        actual = min(fighter.hp, max(0, amount)); fighter.hp -= actual; return actual

    @staticmethod
    def _heal(fighter: FighterState, amount: int) -> int:
        actual = min(max(0, amount), fighter.max_hp - fighter.hp); fighter.hp += actual; return actual

    def _finish_if_needed(self) -> None:
        dead = [i for i, fighter in enumerate(self.fighters) if fighter.hp <= 0]
        if dead:
            self.finished = True
            if len(dead) == 2:
                self.winner = None; self.result = "draw"
            else:
                self.winner = 1 - dead[0]; self.result = "win"

    def _advance(self) -> None:
        actor = self.current
        if actor.character.defense:
            actor.character.defense = max(0, actor.character.defense - 1)
        self.turn_index = 1 - self.turn_index
        if self.turn_index == self.round_start_index:
            self.turn_no += 1


def normalize_character(value: str) -> str:
    key = value.strip().casefold()
    if key not in ALIASES:
        raise ValueError("Персонаж: Вивиан, Люциус, Хадес, Ноктюрн или Морана.")
    return ALIASES[key]


def normalize_action(character: str, value: str) -> str:
    key = value.strip().casefold()
    if key not in ACTION_ALIASES:
        raise ValueError("Неизвестное действие. Используй /battle без параметров для справки.")
    action = ACTION_ALIASES[key]
    if action == "attack" and character == "morana":
        return "bite"
    return action


def render_state(battle: Battle) -> str:
    blocks = []
    for i, fighter in enumerate(battle.fighters):
        marker = " ← ход" if i == battle.turn_index and not battle.finished else ""
        blocks.append(
            "\n".join((
                f"{fighter.name}{marker}",
                f"HP: {fighter.hp}/{fighter.max_hp}",
                f"Навыки: {_render_skills(fighter)}",
                f"Эффекты: {_render_effects(fighter)}",
            ))
        )
    header = f"Бой по правилам {RULES_VERSION} · раунд {battle.turn_no}"
    return f"{header}\n\n" + "\n\n".join(blocks)


def _render_skills(fighter: FighterState) -> str:
    skills: list[str] = []
    for action, label in CHARACTER_ACTIONS[fighter.code]:
        slot = ABILITY_SLOT.get((fighter.code, action))
        cooldown = fighter.cooldowns.get(slot, 0) if slot else 0
        if cooldown > 0:
            skills.append(f"{label} — КД: {cooldown}")
    return "; ".join(skills) or "нет"


def _render_effects(fighter: FighterState) -> str:
    active: list[str] = []
    for effects in (fighter.character.g_effects, fighter.character.b_effects):
        for key, remaining in effects.items():
            if remaining <= 0:
                continue
            label = effect_labels.get(key, key)
            if key in ("burn3", "bleed2", "regen", "heal1", "heal"):
                active.append(f"{label}: {_russian_count(remaining, ('тик', 'тика', 'тиков'))}")
            elif key in ("buff_atak_1", "buff_atak_3"):
                active.append(f"{label} (до следующей атаки)")
            elif key == "weakness2":
                active.append(f"{label} (на следующую атаку)")
            elif key == "spike2":
                active.append(f"{label} (до следующей атаки)")
            else:
                active.append(f"{label}: {remaining}")
    if fighter.character.defense:
        active.append(f"Защита: {_russian_count(fighter.character.defense, ('ход', 'хода', 'ходов'))}")
    if fighter.shoulder_guard:
        active.append("Плечо: следующий входящий урон вдвое меньше")
    if fighter.unstoppable_turns:
        active.append(f"Пробивание защиты: {_russian_count(fighter.unstoppable_turns, ('ход', 'хода', 'ходов'))}")
    if fighter.death_save_armed:
        active.append("Тень смерти: активна")
    return ", ".join(active) or "нет"


def _russian_count(value: int, forms: tuple[str, str, str]) -> str:
    last_two = value % 100
    last = value % 10
    form_index = 2 if 11 <= last_two <= 14 else 0 if last == 1 else 1 if 2 <= last <= 4 else 2
    return f"{value} {forms[form_index]}"


def _damage_amount(value: int) -> str:
    return _russian_count(value, ("урон", "урона", "урона"))


def available_actions(battle: Battle) -> list[tuple[str, str]]:
    fighter = battle.current
    return [
        (action, label)
        for action, label in CHARACTER_ACTIONS[fighter.code]
        if not ((slot := ABILITY_SLOT.get((fighter.code, action))) and fighter.cooldowns.get(slot, 0) > 0)
        and not (action == "ultimate" and fighter.used_ultimate)
    ]


def action_for_label(battle: Battle, label: str) -> str | None:
    return next((action for action, text in CHARACTER_ACTIONS[battle.current.code] if text == label), None)


async def apply_online_action(match: dict[str, object], player_index: int, action: str) -> list[str]:
    """Apply one validated online turn and optionally persist its action record."""

    battle = match.get("battle")
    if not isinstance(battle, Battle):
        raise ValueError("Бой ещё не начался.")
    if player_index != battle.turn_index:
        raise ValueError("Сейчас ход соперника.")

    action_no = int(match["action_no"]) + 1
    turn_no = battle.turn_no
    events = battle.act(action)
    if SAVE_BATTLES_TO_DB:
        from database import record_battle_action

        await record_battle_action(
            int(match["db_battle_id"]),
            action_no,
            turn_no,
            int(match["db_players"][player_index]),
            action,
            {"events": events, "hp": [fighter.hp for fighter in battle.fighters]},
        )
    match["action_no"] = action_no
    return events


async def start_online_battle(match: dict[str, object], first_turn: int) -> Battle:
    """Create the in-memory combat state and optionally persist its record."""
    selected = match["selected"]
    if SAVE_BATTLES_TO_DB:
        from database import create_battle

        players = match["players"]
        match["db_battle_id"] = await create_battle(
            [(int(players[i]), str(selected[i])) for i in range(2)],
            rules_version=RULES_VERSION,
        )
    battle = Battle.create(str(selected[0]), str(selected[1]))
    battle.turn_index = first_turn
    battle.round_start_index = first_turn
    match["battle"] = battle
    return battle


async def persist_online_battle_result(match: dict[str, object], winner_index: int | None, result_type: str) -> None:
    """Persist the completed result and participant statistics when enabled."""
    if not SAVE_BATTLES_TO_DB:
        return

    from database import finish_battle

    winner_db_id = None if winner_index is None else int(match["db_players"][winner_index])
    await finish_battle(int(match["db_battle_id"]), winner_db_id, result_type)
