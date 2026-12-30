"""Pure combat state and rules for a single version 3.8 battle.

This module deliberately does not modify or import the authored character
classes. It owns match state, action timing, and the rules-version adapter.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

RULES_VERSION = "3.8"

CHARACTER_DATA = {
    "vivian": ("Вивиан", 11),
    "lutius": ("Люциус", 15),
    "hades": ("Хадес", 15),
    "nokturt": ("Ноктюрн", 11),
    "morana": ("Морана", 13),
}

ACTION_LABELS = {
    "vivian": [("shield", "🛡️ Щит"), ("sword", "⚔️ Атака мечом"), ("dodge", "💨 Уворот"), ("ultimate", "✨ Ульта")],
    "lutius": [("shoulder", "🛡️ Плечо"), ("sword", "⚔️ Атака мечом"), ("shot", "🏹 Выстрел"), ("ultimate", "✨ Ульта")],
    "hades": [("shot", "🏹 Выстрел"), ("weapon", "⚔️ Атака оружием"), ("helmet", "🪖 Шлем"), ("ultimate", "✨ Ульта")],
    "nokturt": [("sacrifice", "🩸 Жертвенная рука"), ("sword", "⚔️ Атака мечом"), ("dodge", "💨 Уворот")],
    "morana": [("bite", "🩸 Укус"), ("grip", "🩸 Кровавая хватка"), ("dodge", "🌫️ Туман"), ("ultimate", "🌕 Ульта")],
}

COOLDOWNS = {"shield": 2, "dodge": 3, "shoulder": 3, "shot_lutius": 2,
             "shot_hades": 3, "helmet": 3, "sacrifice": 3, "grip": 3,
             "mist": 3, "nokturt_dodge": 2}


@dataclass
class Fighter:
    code: str
    hp: int
    max_hp: int
    initiative: int = 10  # half-points: 10 means 5.0 OI
    cooldowns: dict[str, int] = field(default_factory=dict)
    last_ability: str | None = None
    used_ultimate: bool = False
    used_overcome: bool = False
    dodge_uses: int = 0
    block_turns: int = 0
    dodge_turns: int = 0
    spikes_active: bool = False
    pierce_turns: int = 0
    attack_bonus: int = 0
    weaken_next: bool = False
    burn: list[int] = field(default_factory=list)
    moon_ticks: int = 0
    regen_ticks: int = 0
    blood_rune_tick: bool = False
    rune: str | None = None

    @classmethod
    def create(cls, code: str) -> "Fighter":
        if code not in CHARACTER_DATA:
            raise ValueError(f"Неизвестный персонаж: {code}")
        _, hp = CHARACTER_DATA[code]
        return cls(code, hp, hp)

    @property
    def name(self) -> str:
        return CHARACTER_DATA[self.code][0]


@dataclass
class Battle:
    fighters: list[Fighter]
    first_index: int = 0
    round_no: int = 1
    finished: bool = False
    winner: int | None = None
    pending: list[tuple[int, str, str | None]] = field(default_factory=list)
    history: list[str] = field(default_factory=list)
    rng: random.Random = field(default_factory=random.Random, repr=False)

    @classmethod
    def create(cls, first_code: str, second_code: str, first_index: int = 0) -> "Battle":
        if first_code == second_code:
            raise ValueError("В бою должны быть разные персонажи.")
        return cls([Fighter.create(first_code), Fighter.create(second_code)], first_index)

    @classmethod
    def restore(cls, state: dict[str, Any]) -> "Battle":
        fighters = [Fighter(**item) for item in state["fighters"]]
        pending = [
            (int(player), str(action), rune)
            for player, action, rune in state.get("pending", [])
        ]
        return cls(
            fighters=fighters,
            first_index=int(state.get("first_index", 0)),
            round_no=int(state.get("round", 1)),
            finished=bool(state.get("finished", False)),
            winner=state.get("winner"),
            pending=pending,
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
            if action == "ultimate" and fighter.used_ultimate:
                continue
            cd_key = self._cooldown_key(fighter.code, action)
            if cd_key and fighter.cooldowns.get(cd_key, 0) > 0:
                continue
            available.append((action, label))
        return available

    def submit(self, player: int, action: str, rune: str | None = None) -> list[str]:
        if self.finished:
            raise ValueError("Бой уже завершён.")
        if len(self.pending) >= 2:
            raise ValueError("Раунд уже разрешается.")
        order = self.declaration_order()
        expected = order[len(self.pending)]
        if player != expected:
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
        order = [item[0] for item in self.pending]
        for fighter in self.fighters:
            fighter.initiative = min(20, fighter.initiative + 1)  # +0.5 OI
        self._start_turn_effects(events)
        # Cooldowns that were active before this round expire after both
        # declarations have been accepted; cooldowns created below stay intact.
        self._tick_cooldowns()
        for player, action, rune in self.pending:
            self._apply_action(player, action, rune, events)
            self._try_find_rune(player, action, rune, events)
        for player in range(2):
            self._check_death(player, events)
        if self.finished:
            self.pending.clear()
            self.history.extend(events)
            return events
        self._tick_durations()
        if not self.finished:
            self.round_no += 1
            self.first_index = order[0]
        self.pending.clear()
        self.history.extend(events)
        return events

    def _start_turn_effects(self, events: list[str]) -> None:
        for fighter in self.fighters:
            if fighter.regen_ticks:
                self._heal(fighter, 1, events, "Регенерация")
                fighter.regen_ticks -= 1
            if fighter.blood_rune_tick:
                self._heal(fighter, 1, events, "Руна Крови")
                fighter.blood_rune_tick = False
            if fighter.burn:
                amount = fighter.burn.pop(0)
                self._damage(fighter, amount, events, "Горение")
            if fighter.moon_ticks:
                owner = self.fighters[1 - self.fighters.index(fighter)]
                self._damage(owner, 2, events, "Кровавая луна")
                self._heal(fighter, 1, events, "Кровавая луна")
                fighter.moon_ticks -= 1

    def _apply_action(self, player: int, action: str, rune: str | None, events: list[str]) -> None:
        actor = self.fighters[player]
        target = self.fighters[1 - player]
        actor.last_ability = action
        attack_cost = action in {"sword", "weapon", "shot", "bite", "grip", "ultimate"}
        if action == "sacrifice":
            actor.initiative -= 2
        elif action in {"shield", "dodge", "shoulder", "helmet"}:
            actor.initiative = min(20, actor.initiative + 2)
        elif attack_cost:
            actor.initiative -= 4
        if actor.initiative <= -8:
            actor.initiative = 10
            events.append(f"{actor.name} пропускает ход и восстанавливает ОИ до 5.")
            return

        if action == "shield":
            self._heal(actor, 1, events, "Щит")
            actor.block_turns = 2
            actor.spikes_active = True
            actor.cooldowns["shield"] = 2
            events.append(f"{actor.name} поднимает Щит.")
        elif action in {"dodge"}:
            actor.dodge_turns = 1
            actor.dodge_uses += 1
            key = "nokturt_dodge" if actor.code == "nokturt" else "dodge"
            actor.cooldowns[key] = COOLDOWNS[key]
            events.append(f"{actor.name} готовит уклонение.")
        elif action == "shoulder":
            actor.block_turns = 1
            actor.attack_bonus += 1
            actor.cooldowns["shoulder"] = 3
            events.append(f"{actor.name} использует Плечо: блок и +1 к следующей атаке.")
        elif action == "helmet":
            target.weaken_next = True
            actor.cooldowns["helmet"] = 3
            events.append(f"{actor.name} надевает Шлем: следующая атака врага ослаблена.")
        elif action == "sacrifice":
            self._damage(actor, 1, events, "Жертвенная рука")
            actor.attack_bonus += 3
            actor.cooldowns["sacrifice"] = 3
            events.append(f"{actor.name} готовит усиленную атаку.")
        elif action == "ultimate" and actor.code == "vivian":
            actor.used_ultimate = True
            self._heal(actor, 2, events, "Ульта Вивиан")
            actor.regen_ticks = 3
            events.append("Регенерация Вивиан начнётся со следующего хода.")
        elif action == "ultimate" and actor.code == "lutius":
            actor.used_ultimate = True
            actor.pierce_turns = 3
            events.append("Атаки Люциуса будут пробивать защиту два хода.")
        elif action == "ultimate" and actor.code == "hades":
            actor.used_ultimate = True
            damage = 1 + self.rng.choices([-1, 0, 1], weights=[10, 80, 10])[0]
            damage += actor.attack_bonus + (1 if rune == "fury" else 0)
            if actor.initiative <= -4:
                damage -= 1
            actor.attack_bonus = 0
            self._damage(target, max(0, damage), events, "Ульта Хадеса")
            target.burn = [1, 1, 2]
            events.append("На противника наложено горение: 1, 1, 2.")
        elif action == "ultimate" and actor.code == "nokturt":
            raise ValueError("Тень смерти срабатывает автоматически.")
        elif action == "ultimate" and actor.code == "morana":
            actor.used_ultimate = True
            actor.moon_ticks = 4
            events.append("Кровавая луна начнётся со следующего хода.")
        elif action == "grip":
            self._attack(actor, target, 3, events, rune)
            self._heal(actor, 2, events, "Кровавая хватка")
            actor.cooldowns["grip"] = 3
        elif action == "bite":
            self._attack(actor, target, 3, events, rune)
        elif action == "shot":
            damage = 2 if actor.code == "lutius" else 3
            self._attack(actor, target, damage, events, rune, pierce=True)
            key = "shot_lutius" if actor.code == "lutius" else "shot_hades"
            actor.cooldowns[key] = COOLDOWNS[key]
        elif action in {"sword", "weapon"}:
            self._attack(actor, target, 3, events, rune)
        if rune:
            self._activate_rune(actor, target, rune, action, events)

    def _attack(self, actor: Fighter, target: Fighter, base: int, events: list[str], rune: str | None, pierce: bool = False) -> None:
        damage = base + self.rng.choices([-1, 0, 1], weights=[10, 80, 10])[0]
        if actor.initiative <= -4:
            damage -= 1
        damage += actor.attack_bonus
        actor.attack_bonus = 0
        if rune == "fury":
            damage += 1
        damage = max(0, damage)
        if target.weaken_next:
            damage = max(0, damage - 2)
            target.weaken_next = False
        bypass = pierce or actor.pierce_turns > 0
        if target.dodge_turns > 0:
            target.dodge_turns = 0
            if target.code == "morana":
                target.attack_bonus += 1
            if bypass:
                events.append(f"Уклонение {target.name} пробито.")
            else:
                events.append(f"{target.name} уклоняется от атаки.")
                return
        if not bypass and target.block_turns > 0:
            damage = damage - damage // 2 if target.code == "lutius" else 0
        self._damage(target, damage, events, "Атака")
        if target.spikes_active and target.code == "vivian":
            target.spikes_active = False
            self._damage(actor, 1, events, "Шипы Вивиан")

    def _activate_rune(self, actor: Fighter, target: Fighter, rune: str, action: str, events: list[str]) -> None:
        actor.rune = None
        if rune == "impetus":
            actor.initiative = min(20, actor.initiative + 4)
            events.append(f"{actor.name} активирует Руну Импетуса: +2 ОИ.")
        elif rune == "blood":
            self._heal(actor, 1, events, "Руна Крови")
            actor.blood_rune_tick = True
            events.append("Руна Крови восстановит 1 HP в начале следующего хода.")
        elif rune == "sabotage":
            key = self._cooldown_key(target.code, target.last_ability or "")
            if key and target.cooldowns.get(key, 0) > 0:
                target.cooldowns[key] += 1
                events.append("Руна Саботажа увеличивает ближайший КД противника на ход.")
            else:
                events.append("Руна Саботажа не нашла способность на КД.")
        elif rune == "fury" and action not in {"sword", "weapon", "shot", "bite", "grip"}:
            events.append("Руна Ярости сгорела без атаки.")

    def _try_find_rune(self, player: int, action: str, rune: str | None, events: list[str]) -> None:
        fighter = self.fighters[player]
        if rune is not None or fighter.rune is not None:
            return
        if self.rng.randint(1, 100) <= 15:
            fighter.rune = self.rng.choice(["impetus", "blood", "sabotage", "fury"])
            labels = {"impetus": "Импетуса", "blood": "Крови", "sabotage": "Саботажа", "fury": "Ярости"}
            events.append(f"{fighter.name} нашёл Руну {labels[fighter.rune]}.")

    def _damage(self, fighter: Fighter, amount: int, events: list[str], source: str, allow_overcome: bool = True) -> None:
        amount = max(0, amount)
        fighter.hp -= amount
        events.append(f"{source}: {fighter.name} получает {amount} урона ({max(0, fighter.hp)}/{fighter.max_hp} HP).")
        if fighter.hp <= 0 and fighter.code == "nokturt" and not fighter.used_ultimate:
            fighter.used_ultimate = True
            fighter.hp = min(3, 1 + fighter.dodge_uses)
            fighter.initiative = min(20, fighter.initiative + 2)
            fighter.weaken_next = False
            fighter.burn.clear()
            fighter.moon_ticks = 0
            events.append(f"Тень смерти спасает Ноктюрна: {fighter.hp} HP.")
        elif fighter.hp <= 0 and allow_overcome and not fighter.used_overcome:
            if self.rng.randint(1, 100) <= 12:
                fighter.used_overcome = True
                fighter.hp = 1
                fighter.initiative = max(fighter.initiative, 8)
                events.append(f"Превозмогание срабатывает: {fighter.name} остаётся с 1 HP.")

    def _check_death(self, player: int, events: list[str]) -> None:
        if self.finished:
            return
        if self.fighters[player].hp > 0:
            return
        other = self.fighters[1 - player]
        if other.hp <= 0:
            self.finished = True
            self.winner = None
            events.append("Оба бойца повержены. Ничья.")
        else:
            self.finished = True
            self.winner = 1 - player

    @staticmethod
    def _heal(fighter: Fighter, amount: int, events: list[str], source: str) -> None:
        before = fighter.hp
        fighter.hp = min(fighter.max_hp, fighter.hp + amount)
        if fighter.hp > before:
            events.append(f"{source}: {fighter.name} восстанавливает {fighter.hp - before} HP.")

    def _tick_cooldowns(self) -> None:
        for fighter in self.fighters:
            for key, value in tuple(fighter.cooldowns.items()):
                if value <= 1:
                    fighter.cooldowns.pop(key, None)
                else:
                    fighter.cooldowns[key] = value - 1

    def _tick_durations(self) -> None:
        for fighter in self.fighters:
            fighter.spikes_active = False
            if fighter.block_turns:
                fighter.block_turns -= 1
            if fighter.pierce_turns:
                fighter.pierce_turns -= 1

    @staticmethod
    def _cooldown_key(code: str, action: str) -> str | None:
        if action == "dodge":
            return "nokturt_dodge" if code == "nokturt" else "dodge"
        if action == "shot":
            return "shot_hades" if code == "hades" else "shot_lutius"
        if action == "grip":
            return "grip"
        return action if action in COOLDOWNS else None

    def render(self) -> str:
        rows = [f"Раунд {self.round_no}"]
        for fighter in self.fighters:
            oi = fighter.initiative / 2
            cooldowns = ", ".join(f"{key}: {value}" for key, value in fighter.cooldowns.items()) or "готовы"
            rune = fighter.rune or "нет"
            rows.append(f"{fighter.name}: {max(0, fighter.hp)}/{fighter.max_hp} HP · ОИ {oi:g} · КД {cooldowns} · руна {rune}")
        return "\n".join(rows)

    def snapshot(self) -> dict[str, Any]:
        return {
            "round": self.round_no,
            "first_index": self.first_index,
            "finished": self.finished,
            "winner": self.winner,
            "pending": [list(item) for item in self.pending],
            "history": self.history[-100:],
            "fighters": [fighter.__dict__.copy() for fighter in self.fighters],
        }
