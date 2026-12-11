from templates.character import Character


class Nokturt(Character):
    def __init__(self):
        super().__init__(
            name="Nokturt",
            hp=8,
            abilities={'Жертвенная рука': 0, 'Атака мечом': 0, 'Уворот': 0, 'Ultimate': 0},
        )
        self.dodge_count = 0

    def ability_1(self, target) -> None:
        if self.abilities['Жертвенная рука'] == 0:
            self.hp -= 1
            self.b_effects['buff_atak_3'] = 1
            self.abilities['Жертвенная рука'] = 3
            return True
        return False

    def ability_2(self, target) -> None:
        if self.atack(target, 3):
            return True
        return False

    def ability_3(self, target=None) -> None:
        if self.abilities['Уворот'] == 0:
            self.defense_check(1)
            self.dodge_count += 1
            self.abilities['Уворот'] = 2
            return True
        return False

    def passive(self) -> None:
        if self.ultimate_check():
            self.hp = 1 + min(2, self.dodge_count)
            return True
        return False



'''### 🟣 Ноктюрн — 8 HP
**Роль:** рисковый боец / burst-урон.

| Способность | Эффект | КД |
|---|---|---:|
| Жертвенная рука | Теряет 1 HP, получает +3 к силе атаки на 1 ход | 3 |
| Атака мечом | 3 урона | Нет |
| Ульта: Тень смерти | При смертельном уроне HP не опускается ниже 1; за каждый использованный Уворот порог +1 HP, максимум 3 | 1 раз |
| Уворот | Уклонение на следующем ходу; пробивается эффектами пробития | 2 |

Формула спасения: `min(3, 1 + количество использованных уворотов)`. Счётчик уворотов ведётся за бой.
'''
