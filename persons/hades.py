from templates.character import Character

class Hades(Character):
    def __init__(self):
        super().__init__(
            name="Hades",
            hp=12,
            abilities={'Выстрел': 0, 'Атака оружием': 0, 'Шлем': 0, 'Ultimate': 0,},
        )

    def skill_description(self, number: int) -> str | None:
        return {
            1: "Выстрел: наносит 3 урона сквозь защиту.",
            2: "Оружие: наносит 3 урона.",
            3: "Шлем: ослабляет следующую атаку врага на 2 урона.",
            4: "Ульта: наносит 1 урон сразу, затем накладывает огонь с тремя тиками: 1, 1 и 2 урона.",
        }.get(number)

    def ability_1(self, target) -> None:
        if self.abilities['Выстрел'] == 0:
            if self.atack(target, 3, def_idnor=1):
                self.abilities['Выстрел'] = 3
                return True
            return False
        else:
            return False
        return Error("Failed of code")

    def ability_2(self, target) -> None:
        if self.atack(target, 3):
            return True
        return False  

    def ability_3(self, target) -> None:
        if self.abilities['Шлем'] == 0:
            target.b_effects['weakness2'] = 1
            self.abilities['Шлем'] = 3
            return True
        else:
            return False
        return Error("Failed of code")

    def ultimate(self, target) -> int | bool:
        if self.ultimate_check():
            return target.apply_burning()
        return False


"""
### 🔴 Хадес — 12 HP
**Роль:** контроль / истощение.

| Способность | Эффект | КД |
|---|---|---:|
| Выстрел | 3 урона сквозь блок и уклонение | 3 |
| Атака оружием | 3 урона | Нет |
| Ульта | Горение на 3 тика: 1, 2 и 2 урона; игнорирует защиту | 1 раз |
| Шлем | Ослабляет следующую атаку врага на 2 урона (минимум 0) | 3 |

Горение тикает в начале хода жертвы до её действия. Бот хранит стадию (1/2/3) и оставшиеся тики.
"""
