"""Detection of Markdown code fences and ASCII box-drawing regions.

A "box" is identified by:
  1. A top-left corner ``┌`` (or ``╔`` / ``┏``) on the *top line*.
  2. A top-right corner ``┐`` (or ``╗`` / ``┓``) somewhere to the right on the
     same top line.
  3. A bottom-left corner ``└`` (or ``╚`` / ``┗``) at the *same string column*
     as the top-left corner, on a line further down.

The top and bottom border lines consist entirely of single-width
box-drawing characters, so the string column on those lines equals the
visual column and we can use either interchangeably.
"""

from __future__ import annotations

from dataclasses import dataclass

from ascii_box_aligner.models import (
    BOTTOM_LEFT_CORNERS,
    LEFT_JUNCTIONS,
    TOP_LEFT_CORNERS,
    TOP_RIGHT_CORNERS,
    Box,
    str_index_to_visual,
)

# Maximum per-line drift (in visual columns) we tolerate when tracking a
# vertical wall from top to bottom. The "wrong" input corpus contains boxes
# whose left wall jitters by 1–2 columns over their height; pure exact-match
# detection misses those. We cap drift at ±2 *per line* and ±5 cumulative to
# avoid stitching unrelated walls together.
_PER_LINE_DRIFT_TOL = 2
_TOTAL_DRIFT_TOL = 5

# Characters that may begin the top edge of a "box-like" region: either a
# real top-left corner (``┌``) or a left junction (``├``) that connects to
# an outer box's vertical and opens a horizontal branch leading to a ``┐``.
_BOX_TOP_LEFT_STARTS = TOP_LEFT_CORNERS | LEFT_JUNCTIONS


@dataclass
class CodeFence:
    """A fenced code block in a Markdown document.

    ``start_line``/``end_line`` are inclusive line indices of the fence lines
    themselves (the ```` ``` ```` markers). Content lives strictly between
    them.
    """

    start_line: int
    end_line: int


def find_code_fences(lines: list[str]) -> list[CodeFence]:
    """Find all fenced code blocks in a Markdown document.

    A fence is any line whose first non-whitespace run starts with three or
    more backticks. Fences nest like a stack from the parser's view, but for
    our purposes we only care about top-level fences (alternating open/close).
    Unterminated fences are ignored.
    """
    fences: list[CodeFence] = []
    open_idx: int | None = None
    for i, raw in enumerate(lines):
        stripped = raw.lstrip()
        if stripped.startswith("```"):
            if open_idx is None:
                open_idx = i
            else:
                fences.append(CodeFence(start_line=open_idx, end_line=i))
                open_idx = None
    return fences


def _find_all(line: str, charset: frozenset[str]) -> list[int]:
    return [i for i, ch in enumerate(line) if ch in charset]


def detect_boxes_in_range(
    lines: list[str], start_line: int, end_line: int
) -> list[Box]:
    """Detect all boxes whose top borders are in ``[start_line, end_line)``.

    Multiple boxes per line are supported (side-by-side or nested). For each
    top-left corner we walk the left wall downward (with a small drift
    tolerance, since the *wrong* input may have jittering walls) and accept
    the first row that closes with ``└`` near the wall.

    Coordinates are stored in *visual* columns. Junction-anchored borders
    (``├──── [label] ──┐``) may contain CJK labels, so the string index of
    ``┐`` can differ from its visual column; we explicitly convert here.
    """
    boxes: list[Box] = []

    for top_line in range(start_line, end_line):
        line = lines[top_line]
        for left_str_idx in _find_all(line, _BOX_TOP_LEFT_STARTS):
            # Junction-anchored boxes (starting with ``├``) are only valid if
            # the immediate next character is a horizontal — otherwise this is
            # just a divider row of an outer box, not the start of a sub-box.
            if line[left_str_idx] in LEFT_JUNCTIONS:
                if left_str_idx + 1 >= len(line):
                    continue
                if line[left_str_idx + 1] not in {"─", "═", "━"}:
                    continue

            right_str_idx = _find_top_right(line, left_str_idx)
            if right_str_idx is None:
                continue

            # A junction-anchored box (``├``) only counts as a sub-box if its
            # right terminator is a real top-right *corner* (``┐``) that starts
            # a new descending wall. ``├ … ┤`` is just an outer-box divider row.
            if (
                line[left_str_idx] in LEFT_JUNCTIONS
                and line[right_str_idx] not in TOP_RIGHT_CORNERS
            ):
                continue

            left_col = str_index_to_visual(line, left_str_idx)
            right_col = str_index_to_visual(line, right_str_idx)

            bottom_line = _find_bottom_line(
                lines, top_line + 1, end_line, left_col
            )
            if bottom_line is None:
                continue

            boxes.append(
                Box(
                    top_line=top_line,
                    bottom_line=bottom_line,
                    left_col=left_col,
                    right_col=right_col,
                )
            )

    return boxes


def _wall_visual_cols(line: str) -> list[tuple[int, str]]:
    """Visual columns of every "wall-like" character on ``line``.

    Each entry is ``(visual_col, char)``. We include ``│`` and ``├`` (which
    can carry an open left wall through a row), ``└`` (bottom-left corner that
    closes the wall), ``│``-equivalents (``║``, ``┃``), and the cross
    junctions ``┼``/``╬`` that also pass a vertical through.
    """
    from ascii_box_aligner.models import char_visual_width

    wall_chars = {"│", "║", "┃", "├", "╠", "┣", "└", "╚", "┗", "┼", "╬", "╋"}
    out: list[tuple[int, str]] = []
    vis = 0
    for ch in line:
        if ch in wall_chars:
            out.append((vis, ch))
        vis += char_visual_width(ch)
    return out


_TOP_RIGHT_TERMINATORS = TOP_RIGHT_CORNERS | frozenset(
    {"┤", "╣", "┫", "┬", "╦", "┳"}
)


def _find_top_right(line: str, left_col: int) -> int | None:
    """Find the matching top-right terminator to the right of ``left_col``.

    Accepts a true top-right corner (``┐``) or a junction (``┤``, ``┬``…)
    that closes a branch into an outer box. Returns the first such
    character to the right of ``left_col`` on the same line.

    For side-by-side boxes the algorithm naturally picks the first one's
    closing corner first, then a subsequent ``┌`` for the next box starts
    a new search.
    """
    for j in range(left_col + 1, len(line)):
        if line[j] in _TOP_RIGHT_TERMINATORS:
            return j
    return None


def _find_bottom_line(
    lines: list[str], start: int, end: int, left_col: int
) -> int | None:
    """Walk the left wall downward from ``left_col`` to find the bottom border.

    The "wrong" input corpus contains boxes whose left walls jitter by 1–2
    visual columns between top and bottom (e.g. an inner row has slightly
    different CJK content that shifts the ``│`` left or right). To handle
    this we don't insist on an exact column match. Instead we track an
    expected wall column line-by-line, allowing a small per-line drift.

    On each row we find the nearest wall character to ``expected``. If it's
    a continuation (``│``/``├``/``┼``) we follow it down; if it's a
    bottom-left corner (``└``) we close the box. When both kinds of wall
    sit within drift tolerance, the tiebreak is which one is closer to the
    *original* ``left_col`` — i.e. each box prefers its *own* wall.

    Returns the line index of the bottom border, or ``None`` if no
    plausible bottom can be found in the range.
    """
    from ascii_box_aligner.models import char_visual_width

    cont_chars = {"│", "║", "┃", "├", "╠", "┣", "┼", "╬", "╋"}
    term_chars = BOTTOM_LEFT_CORNERS

    expected = left_col
    for j in range(start, end):
        line = lines[j]
        walls = _wall_visual_cols(line)
        if not walls:
            return None

        best_cont = _nearest(walls, expected, cont_chars)
        best_term = _nearest(walls, expected, term_chars)

        # Drop options that drifted too far this line.
        if best_cont is not None and best_cont[1] > _PER_LINE_DRIFT_TOL:
            best_cont = None
        if best_term is not None and best_term[1] > _PER_LINE_DRIFT_TOL:
            best_term = None
        # …and those that have drifted too far cumulatively from the original.
        if best_cont is not None and abs(best_cont[0] - left_col) > _TOTAL_DRIFT_TOL:
            best_cont = None
        if best_term is not None and abs(best_term[0] - left_col) > _TOTAL_DRIFT_TOL:
            best_term = None

        if best_cont is None and best_term is None:
            return None

        choose_termination: bool
        if best_term is None:
            choose_termination = False
        elif best_cont is None:
            choose_termination = True
        else:
            # Both valid. Whichever is closer to the box's *original* left
            # column wins — each wall prefers its own box.
            cont_orig = abs(best_cont[0] - left_col)
            term_orig = abs(best_term[0] - left_col)
            choose_termination = term_orig < cont_orig

        if choose_termination:
            assert best_term is not None
            col = best_term[0]
            # Sanity: there must be a closing terminator to the right of ``└``.
            vis = 0
            saw_terminator = False
            for c in line:
                if vis > col and c in {"┘", "╝", "┛", "┴", "╩", "┻", "┤", "╣", "┫"}:
                    saw_terminator = True
                    break
                vis += char_visual_width(c)
            if not saw_terminator:
                return None
            return j

        assert best_cont is not None
        expected = best_cont[0]

    return None


def _nearest(
    walls: list[tuple[int, str]], expected: int, allowed: frozenset[str] | set[str]
) -> tuple[int, int] | None:
    """Return ``(visual_col, distance)`` of the closest wall char in ``allowed``."""
    best: tuple[int, int] | None = None
    for col, ch in walls:
        if ch not in allowed:
            continue
        d = abs(col - expected)
        if best is None or d < best[1]:
            best = (col, d)
    return best


def build_nesting_tree(boxes: list[Box]) -> list[Box]:
    """Sort boxes and link them into a parent/child tree.

    Each box's ``parent`` field is set to its *immediate* enclosing box (or
    ``None`` for top-level boxes), and each parent's ``children`` list
    receives that box. The returned list contains only the top-level (root)
    boxes, sorted by ``(top_line, left_col)``.
    """
    # Sort by area descending so parents come before children.
    indexed = sorted(
        boxes,
        key=lambda b: (
            -((b.bottom_line - b.top_line + 1) * (b.right_col - b.left_col + 1)),
            b.top_line,
            b.left_col,
        ),
    )

    for b in boxes:
        b.parent = None
        b.children = []

    for child in indexed:
        smallest_parent: Box | None = None
        for candidate in indexed:
            if candidate is child:
                continue
            if not candidate.contains(child):
                continue
            if smallest_parent is None:
                smallest_parent = candidate
            else:
                cw = (candidate.right_col - candidate.left_col + 1) * (
                    candidate.bottom_line - candidate.top_line + 1
                )
                sw = (smallest_parent.right_col - smallest_parent.left_col + 1) * (
                    smallest_parent.bottom_line - smallest_parent.top_line + 1
                )
                if cw < sw:
                    smallest_parent = candidate
        child.parent = smallest_parent
        if smallest_parent is not None:
            smallest_parent.children.append(child)

    roots = [b for b in boxes if b.parent is None]
    roots.sort(key=lambda b: (b.top_line, b.left_col))
    for b in boxes:
        b.children.sort(key=lambda c: (c.top_line, c.left_col))
    return roots


def post_order(roots: list[Box]) -> list[Box]:
    """Return all boxes in depth-first post-order (innermost first)."""
    out: list[Box] = []

    def visit(b: Box) -> None:
        for c in b.children:
            visit(c)
        out.append(b)

    for r in roots:
        visit(r)
    return out
