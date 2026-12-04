from templates.character import Character

class Morana(Character):
    def __init__(self):
        super().__init__(
            name="Morana",
            hp=10,
            abilities={'Укус': 0, 'Кровавая хватка': 0, 'Туман': 0, 'Ultimate': 0,},
        )

    def ability_1(self, target) -> None:
        if self.atack(target, 2):
            return True
        return False

    def ability_2(self, target) -> None:
        if self.abilities['Кровавая хватка'] == 0:
            if self.atack(target, 3):
                self.hp += 2
                self.abilities['Кровавая хватка'] = 3
                return True
        return False
    
    def ability_3(self, target) -> None:
        if self.abilities['Туман'] == 0:
            if self.atack(target, 2):
                self.g_effects['evasion'] = 1
                self.abilities['Туман'] = 3
                return True
        return False

    def ultimate(self, target) -> None:
        if self.ultimate_check():
            target.b_effects['bleed2'] = 4
            self.g_effects['heal1'] = 4
            return True
        return False


"""### 🩸 Морана — 10 HP
**Роль:** вампир / выживание через урон.

| Способность | Эффект | КД |
|---|---|---:|
| Укус | 2 урона | Нет |
| Кровавая хватка | 3 урона врагу и лечение себе на 2 HP | 3 |
| Ульта: Кровавая луна | 2 урона врагу и +1 HP себе каждый ход в течение 4 тиков (итого 8 урона и 4 лечения) | 1 раз |
| Туман | Уклонение на следующем ходу; если пробито, +1 к атаке на следующий ход | 3 |

Первый тик Кровавой луны происходит в начале хода противника после активации."""