from templates.character import Character, debufs


class Nokturt(Character):
    def __init__(self):
        super().__init__(
            name="Nokturt",
            hp=11,
            abilities={'Жертвенная рука': 0, 'Атака мечом': 0, 'Уворот': 0},
        )
        self.dodge_count = 0
        self.death_shadow_used = False

    def skill_description(self, number: int) -> str | None:
        return {
            1: "Жертвенная рука: отнимает 1 HP и даёт +3 к следующей атаке.",
            2: "Меч: наносит 3 урона.",
            3: "Уворот: защищает от следующей обычной входящей атаки.",
        }.get(number)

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

    def passive(self) -> bool:
        if self.death_shadow_used:
            return False
        self.death_shadow_used = True
        self.hp = 1 + min(2, self.dodge_count)
        for effect in debufs:
            self.b_effects.pop(effect, None)
        return True



'''### 🟣 Ноктюрн — 11 HP
**Роль:** рисковый боец / burst-урон.

| Способность | Эффект | КД |
|---|---|---:|
| Жертвенная рука | Теряет 1 HP, получает +3 к силе атаки на 1 ход | 3 |
| Атака мечом | 3 урона | Нет |
| Пассивка: Тень смерти | Автоматически спасает от первого смертельного урона; за каждый использованный Уворот остаётся +1 HP, максимум 3. Снимает отрицательные эффекты | 1 раз за бой |
| Уворот | Уклонение на следующем ходу; пробивается эффектами пробития | 2 |

Формула спасения: `min(3, 1 + количество использованных уворотов)`. Счётчик уворотов ведётся за бой.
'''
