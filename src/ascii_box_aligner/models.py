"""Data models and visual-width utilities for ASCII box alignment.

A "visual column" is the column you'd see on a terminal: CJK fullwidth
characters occupy 2 columns, regular ASCII characters occupy 1.

The detector and aligner refer to visual columns (not Python string indices)
everywhere except where explicitly noted.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

HORIZONTAL_CHARS = frozenset({"─", "═", "━"})
VERTICAL_CHARS = frozenset({"│", "║", "┃"})

TOP_LEFT_CORNERS = frozenset({"┌", "╔", "┏"})
TOP_RIGHT_CORNERS = frozenset({"┐", "╗", "┓"})
BOTTOM_LEFT_CORNERS = frozenset({"└", "╚", "┗"})
BOTTOM_RIGHT_CORNERS = frozenset({"┘", "╝", "┛"})

LEFT_JUNCTIONS = frozenset({"├", "╠", "┣"})
RIGHT_JUNCTIONS = frozenset({"┤", "╣", "┫"})
TOP_JUNCTIONS = frozenset({"┬", "╦", "┳"})
BOTTOM_JUNCTIONS = frozenset({"┴", "╩", "┻"})
CROSS_JUNCTIONS = frozenset({"┼", "╬", "╋"})

ALL_LEFT_BORDER_CHARS = VERTICAL_CHARS | LEFT_JUNCTIONS
ALL_RIGHT_BORDER_CHARS = VERTICAL_CHARS | RIGHT_JUNCTIONS

# Any character with a vertical stroke through it — i.e. one that *could*
# function as the left or right border of a box on a given row (including
# divider rows where horizontals also pass through the cell).
VERTICAL_BORDER_CHARS = (
    VERTICAL_CHARS
    | LEFT_JUNCTIONS
    | RIGHT_JUNCTIONS
    | CROSS_JUNCTIONS
    | TOP_JUNCTIONS
    | BOTTOM_JUNCTIONS
)

ALL_CORNERS = (
    TOP_LEFT_CORNERS | TOP_RIGHT_CORNERS | BOTTOM_LEFT_CORNERS | BOTTOM_RIGHT_CORNERS
)
ALL_JUNCTIONS = (
    LEFT_JUNCTIONS | RIGHT_JUNCTIONS | TOP_JUNCTIONS | BOTTOM_JUNCTIONS | CROSS_JUNCTIONS
)
ALL_BOX_CHARS = (
    HORIZONTAL_CHARS | VERTICAL_CHARS | ALL_CORNERS | ALL_JUNCTIONS
)


# Codepoint ranges that are Ambiguous-width per Unicode UAX #11 but that
# common monospace fonts (and the test corpora) render as 1-cell, even in
# CJK contexts. Everything else with east_asian_width="A" defaults to 2.
_AMBIGUOUS_NARROW_RANGES: tuple[tuple[int, int], ...] = (
    (0x2190, 0x21FF),  # Arrows: → ← ↓ ↑ etc.
    (0x2500, 0x257F),  # Box Drawing: ─ │ ┌ ┐ ┴ etc.
    (0x2580, 0x259F),  # Block Elements: █ ▌ ▒ etc.
    (0x25A0, 0x25FF),  # Geometric Shapes: ■ □ ▼ ▲ ● ○ etc.
    (0x2600, 0x26FF),  # Misc Symbols
    (0x2700, 0x27BF),  # Dingbats
)


def char_visual_width(ch: str) -> int:
    """Return the visual width of a single character (1 or 2).

    The Unicode "East Asian Width" property distinguishes Fullwidth (F) and
    Wide (W) characters — always 2 columns — from Narrow (Na), Halfwidth (H)
    and Neutral (N) — always 1 column. The remaining "Ambiguous" (A) class
    is the awkward case: it includes both box-drawing characters (1-wide
    everywhere) and things like ``①`` which CJK terminals render 2-wide.

    We use a hand-curated set of "ambiguous but actually narrow" ranges —
    arrows, box drawing, geometric shapes, etc. — and treat everything else
    in the Ambiguous class as 2-wide, matching CJK monospace rendering as
    seen in the corpus.
    """
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("F", "W"):
        return 2
    if eaw == "A":
        cp = ord(ch)
        for lo, hi in _AMBIGUOUS_NARROW_RANGES:
            if lo <= cp <= hi:
                return 1
        return 2
    return 1


def visual_width(s: str) -> int:
    """Return the total visual width of a string (CJK chars count as 2)."""
    return sum(char_visual_width(ch) for ch in s)


def visual_to_str_index(s: str, vis_col: int) -> int:
    """Return the string index whose character starts at the given visual column.

    If `vis_col` lands in the middle of a wide character, return the index of
    that character. If `vis_col` is past the end, return ``len(s)``.
    """
    v = 0
    for i, ch in enumerate(s):
        if v >= vis_col:
            return i
        v += char_visual_width(ch)
    return len(s)


def str_index_to_visual(s: str, str_idx: int) -> int:
    """Return the starting visual column for the character at ``str_idx``."""
    return visual_width(s[:str_idx])


@dataclass
class Box:
    """One detected box.

    Coordinates are *visual* columns. Because top/bottom border lines consist
    entirely of single-width box-drawing characters, visual columns and string
    indices coincide *for those lines only*. For inner content rows that contain
    CJK characters, conversion via ``visual_to_str_index`` is required.
    """

    top_line: int
    bottom_line: int
    left_col: int
    right_col: int
    children: list["Box"] = field(default_factory=list)
    parent: "Box | None" = None

    @property
    def width(self) -> int:
        return self.right_col - self.left_col + 1

    @property
    def inner_width(self) -> int:
        return self.right_col - self.left_col - 1

    def contains(self, other: "Box") -> bool:
        """Whether ``other`` is strictly nested inside this box."""
        if other is self:
            return False
        return (
            self.top_line <= other.top_line
            and self.bottom_line >= other.bottom_line
            and self.left_col <= other.left_col
            and self.right_col >= other.right_col
            and (self.top_line, self.bottom_line, self.left_col, self.right_col)
            != (other.top_line, other.bottom_line, other.left_col, other.right_col)
        )
