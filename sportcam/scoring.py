"""Marcador por sets (pádel): funciones puras. El partido se gana con 2 sets (al mejor de 3)."""
from __future__ import annotations

SETS_TO_WIN = 2


def valid_set(games_a: int, games_b: int) -> bool:
    """Un set se gana 6-0..6-4, 7-5 o 7-6 (desempate). Cualquiera de los dos lados puede ganarlo."""
    if min(games_a, games_b) < 0:
        return False
    hi, lo = max(games_a, games_b), min(games_a, games_b)
    return (hi == 6 and lo <= 4) or (hi == 7 and lo in (5, 6))


def sets_won(sets: list[tuple[int, int]]) -> tuple[int, int]:
    return (sum(a > b for a, b in sets), sum(b > a for a, b in sets))


def sets_winner(sets: list[tuple[int, int]]) -> str | None:
    """'A' o 'B' si alguien ya ganó los sets necesarios; None si el partido sigue."""
    a, b = sets_won(sets)
    return "A" if a >= SETS_TO_WIN else "B" if b >= SETS_TO_WIN else None
