from templates.character import Character

class Vivian(Character):
    def __init__(self):
        super().__init__(
            name="Vivian",
            hp='11',
            abilities={'Щит': 0, 'Атака мечом': 0, 'Уворот': 0, 'Ultimate': 0},
        )

    def skill_description(self, number: int) -> str | None:
        return {
            1: "Щит: лечит на 1 HP, даёт защиту на два хода и шипы до следующей входящей атаки.",
            2: "Меч: наносит 3 урона.",
            3: "Уворот: защищает от следующей обычной входящей атаки.",
            4: "Ульта: лечит на 2 HP и даёт регенерацию на 3 тика.",
        }.get(number)

    def ability_1(self, target = None) -> None:
        if self.abilities['Щит'] == 0:
            if self.defense_check(2):
                self.hp = min(self.max_hp, self.hp + 1)
                self.g_effects['spike2'] = 2
                self.abilities['Щит'] = 2
                return True
            return False
        return False

    def ability_2(self, target) -> None:
        if self.atack(target, 3):
            return True
        return False
    
    def ability_3(self, target = None) -> None:
            if self.abilities['Уворот'] == 0:
                if self.defense_check(1):
                    self.abilities['Уворот'] = 3
                    return True
                return False
            return False

    def ultimate(self) -> None:
        if self.ultimate_check():
            self.hp += 2
            self.g_effects['regen'] = 3
            return True
        return False


"""### 🟢 Вивиан — 11 HP
**Роль:** танк / выживание.

| Способность | Эффект | КД |
|---|---|---:|
| Щит | Лечение +1 HP; блок на 2 хода (активация и следующий). Атакующий в ход активации получает 1 урон от шипов | 2 |
| Атака мечом | 3 урона | Нет |
| Ульта | Мгновенное лечение +2 HP, затем регенерация +1 HP в течение 3 ходов | 1 раз |
| Уворот | Уклонение на следующем ходу; пробивается эффектами пробития | 3 |

Регенерация срабатывает в начале хода Вивиан до её действия.
"""
