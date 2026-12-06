"""Ranks, suits and the rank circle (DESIGN.md 3a).

Ranks are 1 (A) to 13 (K). They wrap: A sits next to both K and 2.
"""

RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")
SUITS = ("c", "d", "h", "s")
DECK = tuple((rank, suit) for suit in SUITS for rank in range(1, 14))


def rank_value(name: str) -> int:
    """'A', '2' ... '10', 'J', 'Q', 'K' (as the card reader writes them) to 1-13."""
    return RANKS.index(name) + 1


def rank_name(value: int) -> str:
    return RANKS[value - 1]


def adjacent(a: int, b: int) -> bool:
    """True when a and b are one apart on the rank circle."""
    return (a - b) % 13 in (1, 12)


def shift(rank: int, step: int) -> int:
    """Move a rank around the circle (a Runner Card's change per move)."""
    return (rank - 1 + step) % 13 + 1


def neighbours(rank: int) -> tuple[int, int]:
    return shift(rank, -1), shift(rank, 1)
