from __future__ import annotations

from dataclasses import dataclass, field
from types import ModuleType


@dataclass
class Character:
    name: str
    hp: int = 100
    abilities: list[object] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Character name cannot be empty")
        if self.hp <= 0:
            raise ValueError("Character HP must be greater than zero")


def _character_from_module(module: ModuleType) -> Character:
    for value in vars(module).values():
        if isinstance(value, type) and value is not Character and issubclass(value, Character):
            return value()

    name = module.__name__.rsplit(".", 1)[-1].replace("_", " ").title()
    return Character(name=name)


def load_characters() -> list[Character]:
    import persons

    modules = [
        value
        for name, value in vars(persons).items()
        if not name.startswith("_")
        and isinstance(value, ModuleType)
        and value.__package__ == persons.__name__
    ]
    return [_character_from_module(module) for module in sorted(modules, key=lambda m: m.__name__)]


def __getattr__(name: str) -> object:
    if name == "CHARACTERS":
        return load_characters()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
