from templates.character import Character

class Lutius(Character):
    def __init__(self):
        super().__init__(
            name="Lutius",
            hp=12,
            abilities={'Плечо': 0, 'Атака мечом': 0, 'Выстрел': 0, 'Ultimate': 0},
        )

    def skill_description(self, number: int) -> str | None:
        return {
            1: "Плечо: уменьшает ближайший входящий урон вдвое и даёт +1 к следующей атаке.",
            2: "Меч: наносит 3 урона.",
            3: "Выстрел: наносит 2 урона сквозь защиту.",
            4: "Ульта: атаки Люциуса пробивают защиту в течение двух ходов.",
        }.get(number)

    def ability_1(self, target = None) -> None:
        if self.abilities['Плечо'] == 0:
            self.g_effects['buff_atak_1'] = 1
            self.abilities['Плечо'] = 3
            return True
        return False

    def ability_2(self, target) -> None:
        if self.atack(target, 3):
            return True
        return False

    def ability_3(self, target) -> None:
        if self.abilities['Выстрел'] == 0:
            if self.atack(target, 2, def_idnor=1):
                self.abilities['Выстрел'] = 2
                return True
        return False

    def ultimate(self, target) -> None:
        if self.ultimate_check():
            target.b_effects['def_idnor2'] = 2
            return True
        return False


"""### 🟡 Люциус — 12 HP
**Роль:** агрессор / пробивание защиты.

| Способность | Эффект | КД |
|---|---|---:|
| Плечо | Блокирует половину входящего урона с округлением вниз; даёт +1 к атаке на 1 ход | 3 |
| Атака мечом | 3 урона | Нет |
| Ульта | На протяжении 2 ходов (активация и следующий) атаки нельзя заблокировать или отклонить | 1 раз |
| Выстрел | 2 урона сквозь блок и уклонение | 2 |

Примеры плеча: входящий урон 3 → блок 1; урон 4 → блок 2."""
