"""The lures of World of Warcraft: Forever and the macro that puts each on the pole. No Tk."""

from __future__ import annotations

from dataclasses import dataclass

POLE_SLOT = 16  # the main-hand inventory slot, where the fishing pole is


@dataclass(frozen=True)
class Lure:
    name: str
    bonus: int  # fishing skill while it lasts
    minutes: int  # how long it lasts; the keypress interval to set


LURES: tuple[Lure, ...] = (
    Lure("Shiny Bauble", 25, 10),
    Lure("Nightcrawlers", 50, 10),
    Lure("Aquadynamic Fish Lens", 50, 10),
    Lure("Bright Baubles", 75, 10),
    Lure("Flesh Eating Worm", 75, 10),
    Lure("Aquadynamic Fish Attractor", 100, 5),
)


def macro(lure: Lure) -> str:
    """The game macro: show the lure's tooltip on the button, use it, apply it to the pole."""
    return f"#showtooltip\n/use {lure.name}\n/use {POLE_SLOT}"
