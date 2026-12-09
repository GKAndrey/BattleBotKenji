from __future__ import annotations

from dataclasses import dataclass, field
from typing import Type

from persons.hades import Hades
from persons.lutius import Lutius
from persons.morana import Morana
from persons.nokturt import Nokturt
from persons.vivian import Vivian
from templates.character import Character

RULES_VERSION = "3.5"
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
    shield_turns: int = 0
    shield_skip_decay: bool = False
    shield_spikes: bool = False
    dodge_ready: bool = False
    shoulder_guard: bool = False
    attack_bonus: int = 0
    bonus_turns: int = 0
    bonus_created_this_action: bool = False
    unstoppable_turns: int = 0
    helmet_weakness: bool = False
    burn_ticks: int = 0
    burn_stage: int = 0
    regen_ticks: int = 0
    lunar_ticks: int = 0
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
            character.b_effects.setdefault("weakness2", 0)
            character.b_effects.setdefault("buff_atak_1", 0)
            character.b_effects.setdefault("buff_atak_3", 0)
            character.g_effects.setdefault("spike2", 0)
            character.g_effects.setdefault("regen", 0)
            fighters.append(FighterState(character=character, code=code, max_hp=max_hp))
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
                actor.attack_bonus = 0
                actor.character.b_effects["buff_atak_1"] = 0
                actor.character.b_effects["buff_atak_3"] = 0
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
        if fighter.burn_ticks:
            damage = 1 if fighter.burn_stage == 1 else 2
            fighter.burn_stage += 1
            fighter.burn_ticks -= 1
            self._damage(fighter, damage)
            events.append(f"Горение наносит {damage} урона {fighter.name}.")
        character = fighter.character
        if fighter.regen_ticks:
            self._heal(fighter, 1)
            fighter.regen_ticks -= 1
            character.g_effects["regen"] = fighter.regen_ticks
            events.append(f"Регенерация лечит {fighter.name} на 1 HP.")
        for source in self.fighters:
            if source is not fighter and source.lunar_ticks:
                dealt = self._damage(fighter, 2)
                self._heal(source, 1)
                source.lunar_ticks -= 1
                events.append(f"Кровавая луна: {fighter.name} получает {dealt}, {source.name} лечится на 1 HP.")

    def _perform(self, a: FighterState, t: FighterState, action: str, events: list[str]) -> None:
        c = a.character
        if action == "shield" and a.code == "vivian":
            c.ability_1()
            a.shield_turns = 2; a.shield_skip_decay = True; a.shield_spikes = True
            c.defense = 2; c.g_effects["spike2"] = 1
            events.append("Щит: +1 HP, блок на два хода и шипы до следующего входящего удара.")
        elif action == "attack" and a.code in ("vivian", "lutius", "hades", "nokturt"):
            self._attack(a, t, 3, events)
        elif action == "shoulder" and a.code == "lutius":
            c.ability_1()
            a.shoulder_guard = True; a.attack_bonus = 1; a.bonus_turns = 1; a.bonus_created_this_action = True
            c.defense = 1; c.b_effects["buff_atak_1"] = 1
            events.append("Плечо: блокирует часть ближайшей атаки и даёт +1 к следующей атаке.")
        elif action == "shot" and a.code in ("lutius", "hades"):
            self._attack(a, t, 2 if a.code == "lutius" else 3, events, pierce=True)
            c.abilities["Выстрел"] = 2 if a.code == "lutius" else 3
        elif action == "helmet" and a.code == "hades":
            c.ability_3(t.character)
            t.helmet_weakness = True
            events.append("Шлем ослабит следующую атаку врага на 2.")
        elif action == "sacrifice" and a.code == "nokturt":
            c.ability_1(t.character)
            a.attack_bonus = 3; a.bonus_turns = 1; a.bonus_created_this_action = True
            events.append("Жертвенная рука: −1 HP, +3 к следующей атаке.")
        elif action == "dodge" and a.code in ("vivian", "nokturt"):
            c.ability_3()
            a.dodge_ready = True
            if a.code == "nokturt":
                a.character.dodge_count = getattr(c, "dodge_count", 0)
            events.append(f"{a.name} готовится уклониться от следующей атаки.")
        elif action == "ultimate" and a.code == "nokturt":
            c.ultimate_check(); a.used_ultimate = True; a.death_save_armed = True
            events.append("Тень смерти активирована и спасёт от смертельного урона.")
        elif action == "bite" and a.code == "morana":
            self._attack(a, t, 2, events)
        elif action == "grip" and a.code == "morana":
            self._attack(a, t, 3, events); self._heal(a, 2); c.abilities["Кровавая хватка"] = 3
            events.append("Кровавая хватка лечит Морану на 2 HP.")
        elif action == "fog" and a.code == "morana":
            c.ability_3(t.character); a.dodge_ready = True
            events.append("Морана скрывается в тумане.")
        elif action == "ultimate" and a.code == "vivian":
            c.ultimate_check(); a.used_ultimate = True; self._heal(a, 2)
            a.regen_ticks = 3 if not self.regen_includes_activation_turn else 2
            c.g_effects["regen"] = a.regen_ticks
            events.append("Ульта Вивиан: +2 HP и регенерация на три тика.")
        elif action == "ultimate" and a.code == "lutius":
            c.ultimate_check(); a.used_ultimate = True; a.unstoppable_turns = 2
            events.append("Ульта Люциуса: атаки пробивают блок и уклонение на два хода.")
        elif action == "ultimate" and a.code == "hades":
            c.ultimate_check(); a.used_ultimate = True; t.burn_ticks = 3; t.burn_stage = 1
            t.character.b_effects["burn3"] = 3
            events.append("Ульта Хадеса накладывает горение: 1, 2 и 2 урона.")
        elif action == "ultimate" and a.code == "morana":
            c.ultimate_check(); a.used_ultimate = True; a.lunar_ticks = 4
            events.append("Кровавая луна начнёт тикать в начале следующего хода противника.")
        else:
            raise ValueError(f"Действие «{action}» недоступно персонажу {a.name}.")

    def _attack(self, a: FighterState, t: FighterState, base: int, events: list[str], *, pierce: bool = False) -> None:
        damage = max(0, base + a.attack_bonus)
        if t.helmet_weakness:
            damage = max(0, damage - 2); t.helmet_weakness = False
            t.character.b_effects["weakness2"] = 0
            events.append("Шлем ослабляет атаку на 2.")
        unstoppable = a.unstoppable_turns > 0
        bypass = pierce or unstoppable
        if t.code == "lutius" and t.shoulder_guard:
            damage = max(0, damage - damage // 2); t.shoulder_guard = False
            events.append("Плечо блокирует половину урона (округление вниз).")
        if not bypass and t.dodge_ready:
            t.dodge_ready = False; t.character.defense = 0
            if t.code == "morana":
                t.attack_bonus = 1; t.bonus_turns = 1
                t.character.b_effects["buff_atak_1"] = 1
            events.append(f"{t.name} уклоняется от атаки.")
            return
        if bypass and t.dodge_ready:
            t.dodge_ready = False
            t.character.defense = 0
            if t.code == "morana":
                t.attack_bonus = 1; t.bonus_turns = 1
                t.character.b_effects["buff_atak_1"] = 1
                events.append("Туман пробит: Морана получает +1 к следующей атаке.")
        if not bypass and t.shield_turns:
            damage = 0
            events.append("Щит полностью блокирует атаку.")
        actual = self._damage(t, damage)
        events.append(f"{a.name} наносит {actual} урона.")
        if t.shield_spikes:
            t.shield_spikes = False; t.character.g_effects["spike2"] = 0
            self._damage(a, 1); events.append(f"Шипы наносят {a.name} 1 урон.")
        if a.attack_bonus:
            a.attack_bonus = 0; a.bonus_turns = 0
            a.character.b_effects["buff_atak_1"] = 0; a.character.b_effects["buff_atak_3"] = 0
        if t.hp == 0 and t.code == "nokturt" and t.death_save_armed:
            t.hp = min(3, 1 + getattr(t.character, "dodge_count", 0))
            t.death_save_armed = False
            events.append(f"Тень смерти спасает Ноктюрна: остаётся {t.hp} HP.")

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
        if actor.shield_turns and actor.shield_skip_decay:
            actor.shield_skip_decay = False
        elif actor.shield_turns:
            actor.shield_turns -= 1
            actor.character.defense = max(0, actor.shield_turns)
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
    rows = [f"Бой по правилам {RULES_VERSION} · раунд {battle.turn_no}"]
    for i, fighter in enumerate(battle.fighters):
        marker = " ← ход" if i == battle.turn_index and not battle.finished else ""
        cooldowns = ", ".join(f"{name}: {count}" for name, count in fighter.cooldowns.items() if count > 0) or "нет"
        rows.append(f"{fighter.name}: {fighter.hp}/{fighter.max_hp} HP · КД: {cooldowns}{marker}")
    return "\n".join(rows)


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
    """Apply one validated online turn and persist its action record."""
    from database import record_battle_action

    battle = match.get("battle")
    if not isinstance(battle, Battle):
        raise ValueError("Бой ещё не начался.")
    if player_index != battle.turn_index:
        raise ValueError("Сейчас ход соперника.")

    action_no = int(match["action_no"]) + 1
    turn_no = battle.turn_no
    events = battle.act(action)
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
    """Create and persist the combat state for a matched pair."""
    from database import create_battle

    players = match["players"]
    selected = match["selected"]
    db_battle_id = await create_battle(
        [(int(players[i]), str(selected[i])) for i in range(2)],
        rules_version=RULES_VERSION,
    )
    battle = Battle.create(str(selected[0]), str(selected[1]))
    battle.turn_index = first_turn
    battle.round_start_index = first_turn
    match["db_battle_id"] = db_battle_id
    match["battle"] = battle
    return battle


async def persist_online_battle_result(match: dict[str, object], winner_index: int | None, result_type: str) -> None:
    """Persist the completed result and participant statistics."""
    from database import finish_battle

    winner_db_id = None if winner_index is None else int(match["db_players"][winner_index])
    await finish_battle(int(match["db_battle_id"]), winner_db_id, result_type)
