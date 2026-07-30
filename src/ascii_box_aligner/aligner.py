"""Alignment of detected boxes.

Algorithm (high level)
----------------------

1.  Find all fenced code blocks in the Markdown text.
2.  Inside each fenced block, detect boxes via top-left / top-right /
    bottom-left corners.
3.  Build a parent/child tree so that nested boxes can be aligned
    *innermost first*.
4.  For each box, in post-order:

    a.  Locate the **outer right wall** on each content row (not merely the
        ``│`` nearest the nominal right edge):

        - exclude anchors inside children *and* side-by-side siblings
        - ignore anchors under trailing callouts (``← …``)
        - leaf **table** rows (many pure ``│`` cells) use the rightmost
          remaining wall so overflowing table bodies force a correct width

    b.  Compute required right from meaningful content; clamp with:

        - parent right wall (child must not outrun parent before parent grows)
        - right-hand sibling left edge (side-by-side non-overlap)

    c.  Redraw top/bottom borders; when growing into free gap, consume only
        elastic suffix cells so siblings/callouts keep their columns.

    d.  Realign content rows so the outer wall lands on the solved column.

5.  Glue the modified lines back together.

Coordinates are expressed in *visual columns* throughout, except where a
function explicitly returns a string index for line slicing.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ascii_box_aligner.detector import (
    build_nesting_tree,
    detect_boxes_in_range,
    find_code_fences,
    post_order,
)
from ascii_box_aligner.models import (
    ALL_LEFT_BORDER_CHARS,
    BOTTOM_JUNCTIONS,
    BOTTOM_LEFT_CORNERS,
    BOTTOM_RIGHT_CORNERS,
    CROSS_JUNCTIONS,
    HORIZONTAL_CHARS,
    LEFT_JUNCTIONS,
    RIGHT_JUNCTIONS,
    TOP_JUNCTIONS,
    TOP_LEFT_CORNERS,
    TOP_RIGHT_CORNERS,
    VERTICAL_BORDER_CHARS,
    VERTICAL_CHARS,
    Box,
    char_visual_width,
    str_index_to_visual,
    visual_to_str_index,
    visual_width,
)

# Recognize top/bottom closing corners as right-edge anchors (inner box tops
# are horizontal borders ending in ``┐``, not ``│``).
_RIGHT_EDGE_ANCHOR_CHARS = VERTICAL_BORDER_CHARS | TOP_RIGHT_CORNERS | BOTTOM_RIGHT_CORNERS

# Padding cells between last meaningful content and the right border.
_PADDING = 1


@dataclass
class _AlignState:
    """Mutable state shared across all boxes during a single alignment pass."""

    lines: list[str]
    # Box → new (visual) right column. Once a box is processed its entry here
    # reflects the column its right border will end up at.
    new_right: dict[int, int]


def align_text(text: str) -> str:
    """Align all ASCII boxes inside fenced code blocks of ``text``.

    Preserves the trailing newline (or lack thereof) of the input.
    """
    has_trailing_newline = text.endswith("\n")
    raw_lines = text.split("\n")
    if has_trailing_newline:
        # split() leaves an empty trailing element when the text ends with \n
        raw_lines.pop()

    state = _AlignState(lines=list(raw_lines), new_right={})

    fences = find_code_fences(state.lines)
    for fence in fences:
        boxes = detect_boxes_in_range(
            state.lines, fence.start_line + 1, fence.end_line
        )
        roots = build_nesting_tree(boxes)
        for box in post_order(roots):
            _align_box(state, box)

    out = "\n".join(state.lines)
    if has_trailing_newline:
        out += "\n"
    return out


def _clamp_required_with_interior_wall_modal(
    state: _AlignState,
    box: Box,
    original_right: int,
    required: int,
) -> int:
    """Undo a bogus **single-column** widen caused by one jittering ``│`` row.

    Most interior rows agree on ``modal == original_right`` but ``│`` lands one
    column right on a rare row (often CJK spacing). ``max()`` then bumps
    ``required`` to ``original_right + 1`` and wrecks neighbours (issue #9).

    We only clamp when the widen is exactly one column — wider growth is treated
    as real overflow.
    """
    if required != original_right + 1:
        return required

    samples: list[int] = []
    for line_idx in range(box.top_line + 1, box.bottom_line):
        line = state.lines[line_idx]
        if box.left_col >= visual_width(line):
            continue
        if _is_divider_line(line, box, original_right):
            continue
        idx = _find_box_right_border_str_idx(line, box, state)
        if idx is None:
            continue
        samples.append(str_index_to_visual(line, idx))

    if not samples:
        return required

    modal = Counter(samples).most_common(1)[0][0]
    if modal != original_right:
        return required

    hi = sum(1 for s in samples if s > modal)
    max_allow_hi = max(1, len(samples) // 8)
    if hi <= max_allow_hi:
        return original_right

    return required


def _align_box(state: _AlignState, box: Box) -> None:
    """Compute new right_col, redraw borders, realign content lines."""
    original_right = box.right_col
    required = original_right

    for line_idx in range(box.top_line + 1, box.bottom_line):
        line = state.lines[line_idx]
        line_required = _required_right_col_for_line(line, box, state)
        if line_required is not None:
            required = max(required, line_required)

    required = _clamp_required_with_interior_wall_modal(
        state, box, original_right, required
    )

    # Nesting / sibling caps (test 4):
    # - A child must not grow past its parent's *current* right wall. The
    #   parent is aligned later and will expand if needed; allowing the child
    #   to run past the parent wall lets it swallow side-by-side cousins.
    # - A box must not grow into a right-hand sibling's column range.
    if box.parent is not None:
        required = min(required, box.parent.right_col)
        for sib in box.parent.children:
            if sib is not box and sib.left_col > box.left_col:
                required = min(required, sib.left_col - 2)

    box.right_col = required
    state.new_right[id(box)] = required

    # Top border: redraw, unless it has labels/text we'd clobber and width
    # hasn't changed — then only snap the elastic dash run before ``┐``.
    top_line = state.lines[box.top_line]
    if _border_has_labels(top_line, box, original_right) and box.right_col == original_right:
        state.lines[box.top_line] = _snap_horizontal_closure(
            top_line, box, original_right, bottom=False
        )
    elif _border_has_labels(top_line, box, original_right):
        pass  # Width grew and labels present — unsafe to auto-redraw.
    else:
        state.lines[box.top_line] = _redraw_top_border(top_line, box, original_right)

    bottom_line = state.lines[box.bottom_line]
    bottom_right_hint = _closing_corner_visual(
        bottom_line,
        box.left_col,
        original_right,
        BOTTOM_RIGHT_CORNERS | RIGHT_JUNCTIONS,
    )
    if bottom_right_hint is None:
        bottom_right_hint = original_right
    if (
        _border_has_labels(bottom_line, box, bottom_right_hint)
        and box.right_col == original_right
    ):
        state.lines[box.bottom_line] = _snap_horizontal_closure(
            bottom_line, box, bottom_right_hint, bottom=True
        )
    elif _border_has_labels(bottom_line, box, bottom_right_hint):
        pass
    else:
        state.lines[box.bottom_line] = _redraw_bottom_border(
            bottom_line, box, original_right
        )

    for line_idx in range(box.top_line + 1, box.bottom_line):
        line = state.lines[line_idx]
        if _is_divider_line(line, box, original_right):
            state.lines[line_idx] = _redraw_divider_line(
                line, box, original_right
            )
        else:
            state.lines[line_idx] = _realign_content_line(line, box, state)


def _closing_corner_visual(
    line: str,
    left_vis: int,
    hint_vis: int,
    candidates: frozenset[str],
) -> int | None:
    """Visual column of the closing corner/junction nearest ``hint_vis``.

    Only considers characters strictly to the right of ``left_vis``.
    """
    best_vis: int | None = None
    best_dist = 10**9
    vis = 0
    for _i, ch in enumerate(line):
        if vis > left_vis and ch in candidates:
            d = abs(vis - hint_vis)
            if d < best_dist:
                best_dist = d
                best_vis = vis
        vis += char_visual_width(ch)
    return best_vis


def _border_has_labels(line: str, box: Box, original_right: int) -> bool:
    """Whether a border line (top or bottom) contains non-structural content.

    Borders sometimes carry inline labels — e.g.
    ``├──── [仅生成] ─────────────────────────────────────────┐`` — that we
    must not clobber with a plain ``├────────────────────────────────────┐``
    redraw. If anything between the left and right corners is *not* a
    horizontal, corner, junction or space, we treat the border as labelled.
    """
    left_s = visual_to_str_index(line, box.left_col + 1)
    right_s = visual_to_str_index(line, original_right)
    interior = line[left_s:right_s]
    structural = (
        HORIZONTAL_CHARS
        | TOP_LEFT_CORNERS
        | TOP_RIGHT_CORNERS
        | BOTTOM_LEFT_CORNERS
        | BOTTOM_RIGHT_CORNERS
        | LEFT_JUNCTIONS
        | RIGHT_JUNCTIONS
        | TOP_JUNCTIONS
        | BOTTOM_JUNCTIONS
        | CROSS_JUNCTIONS
    )
    for ch in interior:
        if ch == " " or ch in structural:
            continue
        return True
    return False


def _snap_horizontal_closure(
    line: str, box: Box, hint_right_vis: int, *, bottom: bool
) -> str:
    """Slide ``┐``/``┘`` horizontally by resizing only the preceding ``─`` run."""
    corners = BOTTOM_RIGHT_CORNERS if bottom else TOP_RIGHT_CORNERS
    cur_vis = _closing_corner_visual(line, box.left_col, hint_right_vis, corners)
    if cur_vis is None:
        return line
    delta = box.right_col - cur_vis
    if delta == 0:
        return line

    ci = visual_to_str_index(line, cur_vis)
    if ci >= len(line) or line[ci] not in corners:
        return line

    i = ci - 1
    while i >= 0 and line[i] in HORIZONTAL_CHARS:
        i -= 1
    run_start = i + 1
    old_len = ci - run_start
    new_len = old_len + delta
    if new_len < 0:
        return line
    hz = _detect_horizontal_in_segment(line[run_start:ci]) or "─"
    return line[:run_start] + hz * new_len + line[ci:]


# ---------------------------------------------------------------------------
# Required width computation
# ---------------------------------------------------------------------------


def _required_right_col_for_line(
    line: str, box: Box, state: _AlignState
) -> int | None:
    """Lowest right column at which ``box``'s right border can sit on ``line``.

    Returns ``None`` if the line is too short to even contain the box's left
    border — in that case we won't grow the box because of this line.
    """
    if box.left_col >= visual_width(line):
        return None

    # The right border on this line is the box-border character we are about
    # to place at box.new_right_col. We want to know how far right the
    # *content* (everything that isn't that right border) reaches.
    right_str_idx = _find_box_right_border_str_idx(line, box, state)
    if right_str_idx is None:
        # No right border found — measure content from box.left_col + 1 to end
        content_segment = line[
            visual_to_str_index(line, box.left_col + 1) :
        ]
    else:
        content_segment = line[
            visual_to_str_index(line, box.left_col + 1) : right_str_idx
        ]

    rightmost = _rightmost_content_visual_col(
        line, box.left_col + 1, content_segment
    )
    if rightmost is None:
        return None
    # Table rows stay flush (``│总价│``); ordinary text keeps one pad cell.
    pad = 0 if (not box.children and _line_looks_like_table(line, box.left_col)) else _PADDING
    return rightmost + pad + 1


def _rightmost_content_visual_col(
    line: str, segment_start_vis: int, segment: str
) -> int | None:
    """Visual column of the rightmost *meaningful* character in ``segment``.

    "Meaningful" means a character that the user wouldn't expect us to delete
    or shrink: text, CJK, corners, vertical lines, junctions — anything but
    spaces and horizontal-line characters (``─``/``═``/``━``). Horizontals
    are excluded because they are typically stretchable arrows/dividers and
    forcing the box to widen for them tends to make the diagram worse rather
    than better.

    ``segment_start_vis`` is the visual column at which the segment begins.
    The result is the column of the *last cell* occupied by the rightmost
    meaningful character (i.e. for a CJK char, its right-hand cell).
    """
    if not segment:
        return None

    last_meaningful_offset: int | None = None
    vis = 0
    for ch in segment:
        w = char_visual_width(ch)
        if ch != " " and ch not in HORIZONTAL_CHARS:
            last_meaningful_offset = vis + w - 1
        vis += w

    if last_meaningful_offset is None:
        return None
    return segment_start_vis + last_meaningful_offset


def _find_box_right_border_str_idx(
    line: str, box: Box, state: _AlignState
) -> int | None:
    """Locate the string index of the right-border character for ``box``.

    Strategy:
      1. Collect right-edge anchors; skip those inside a *child* range
         (inclusive — a child's ``┐`` is not the parent's wall).
      2. Skip anchors inside a *side-by-side sibling* that vertically
         overlaps this box (test 4). Stacked siblings (same columns, different
         rows) are NOT excluded — they share a column range but not a row.
      3. Drop anchors at/after a trailing callout (``← …``).
      4. **Leaf table rows** (many pure ``│`` strokes, no child boxes): use
         the rightmost remaining anchor so overflowing table cells force a
         correct outer wall (test 8).
      5. Otherwise pick the anchor nearest ``box.right_col``.
    """
    child_ranges = _child_visual_ranges(box, state)
    sibling_ranges = _side_by_side_sibling_ranges(box)

    border_positions: list[tuple[int, int]] = []  # (vis_col, str_idx)
    vis = 0
    for i, ch in enumerate(line):
        if ch in _RIGHT_EDGE_ANCHOR_CHARS:
            border_positions.append((vis, i))
        vis += char_visual_width(ch)

    if not border_positions:
        return None

    # Trailing callout: ignore anchors under/after ``←``.
    callout_vis: int | None = None
    vis = 0
    for ch in line:
        if ch in {"←", "⬅"}:
            callout_vis = vis
            break
        vis += char_visual_width(ch)

    candidates: list[tuple[int, int]] = []
    for v, s in border_positions:
        if v <= box.left_col:
            continue
        if any(lo <= v <= hi for lo, hi in child_ranges):
            continue
        if any(lo <= v <= hi for lo, hi in sibling_ranges):
            continue
        if callout_vis is not None and v >= callout_vis:
            continue
        candidates.append((v, s))

    if not candidates:
        return None

    if not box.children and _line_looks_like_table(line, box.left_col):
        return max(candidates, key=lambda x: x[0])[1]

    return min(candidates, key=lambda x: abs(x[0] - box.right_col))[1]


def _side_by_side_sibling_ranges(box: Box) -> list[tuple[int, int]]:
    """Ranges of siblings that share rows and sit to the right of ``box``."""
    if box.parent is None:
        return []
    out: list[tuple[int, int]] = []
    for s in box.parent.children:
        if s is box:
            continue
        # Vertical overlap?
        if s.bottom_line < box.top_line or box.bottom_line < s.top_line:
            continue
        # Strictly to the right (side-by-side), not stacked.
        if s.left_col > box.left_col:
            out.append((s.left_col, s.right_col))
    return out


def _line_looks_like_table(line: str, left_col: int) -> bool:
    """True when ``line`` has many pure verticals (table cells), not tree bullets."""
    pure = 0
    vis = 0
    for ch in line:
        if ch in VERTICAL_CHARS and vis > left_col:
            pure += 1
        vis += char_visual_width(ch)
    return pure >= 4


def _child_visual_ranges(box: Box, state: _AlignState) -> list[tuple[int, int]]:
    """Inclusive ``(left, right)`` visual ranges of all of ``box``'s descendants.

    Uses each descendant's *current* right_col (post-alignment) so the ranges
    reflect any widening that already happened.
    """
    ranges: list[tuple[int, int]] = []

    def visit(b: Box) -> None:
        for c in b.children:
            ranges.append((c.left_col, c.right_col))
            visit(c)

    visit(box)
    return ranges


# ---------------------------------------------------------------------------
# Border redraw
# ---------------------------------------------------------------------------


def _redraw_top_border(line: str, box: Box, original_right: int) -> str:
    """Redraw the top border within ``[box.left_col, box.right_col]``.

    Top borders are made of single-width characters, so string column ==
    visual column. ``original_right`` is the position of ``┐`` before this
    alignment pass — we use it to recover any junction characters that fell
    inside the original range and need to be preserved at their *original*
    positions where they still fit.
    """
    return _redraw_horizontal_border(
        line,
        box,
        original_right,
        left_corner_set=TOP_LEFT_CORNERS,
        right_corner_set=TOP_RIGHT_CORNERS,
        default_left="┌",
        default_right="┐",
        # Horizontal borders may carry ┴ on the top edge or ┬ on the bottom
        # edge where branches meet — preserve both families.
        keep_junctions=TOP_JUNCTIONS | BOTTOM_JUNCTIONS | CROSS_JUNCTIONS,
    )


def _redraw_bottom_border(line: str, box: Box, original_right: int) -> str:
    return _redraw_horizontal_border(
        line,
        box,
        original_right,
        left_corner_set=BOTTOM_LEFT_CORNERS,
        right_corner_set=BOTTOM_RIGHT_CORNERS,
        default_left="└",
        default_right="┘",
        keep_junctions=TOP_JUNCTIONS | BOTTOM_JUNCTIONS | CROSS_JUNCTIONS,
    )


def _redraw_horizontal_border(
    line: str,
    box: Box,
    original_right: int,
    *,
    left_corner_set: frozenset[str],
    right_corner_set: frozenset[str],
    default_left: str,
    default_right: str,
    keep_junctions: frozenset[str],
) -> str:
    """Shared implementation for top/bottom border redrawing.

    ``box.left_col``, ``box.right_col``, and ``original_right`` are *visual*
    columns. The portion of ``line`` strictly before ``left_col`` and after
    the trimmed tail is preserved verbatim.
    """
    left_vis = box.left_col
    right_vis = box.right_col

    prefix_end = visual_to_str_index(line, left_vis)
    prefix = line[:prefix_end]

    horizontal = _pick_horizontal_char_visual(line, left_vis, original_right)

    left_idx = visual_to_str_index(line, left_vis)
    left_char = default_left
    if left_idx < len(line) and line[left_idx] in left_corner_set:
        left_char = line[left_idx]

    orig_right_idx = visual_to_str_index(line, original_right)
    right_char = default_right
    if orig_right_idx < len(line) and line[orig_right_idx] in right_corner_set:
        right_char = line[orig_right_idx]

    junction_positions: dict[int, str] = {}
    vis = 0
    for i, ch in enumerate(line):
        if vis <= left_vis:
            vis += char_visual_width(ch)
            continue
        if vis >= original_right:
            break
        if ch in keep_junctions and vis < right_vis:
            junction_positions[vis] = ch
        vis += char_visual_width(ch)

    seg_len = right_vis - left_vis + 1
    new_segment = [horizontal] * seg_len
    new_segment[0] = left_char
    new_segment[-1] = right_char
    for vis_col, ch in junction_positions.items():
        idx_in_seg = vis_col - left_vis
        if 0 <= idx_in_seg < len(new_segment):
            new_segment[idx_in_seg] = ch

    old_right_vis = _find_old_right_corner_visual(
        line, left_vis, original_right, right_corner_set
    )
    trailing_vis = max(right_vis + 1, old_right_vis + 1)
    # Only strip leftover *horizontal* / right-corner junk from our own
    # border. Never skip left-corners — those often begin a sibling box on
    # the same row (test 4).
    trailing_vis = _skip_visual_border_junk(
        line,
        trailing_vis,
        HORIZONTAL_CHARS | right_corner_set,
    )
    suffix_start = visual_to_str_index(line, trailing_vis)
    suffix = line[suffix_start:] if suffix_start <= len(line) else ""

    return (prefix + "".join(new_segment) + suffix).rstrip()


def _find_old_right_corner_visual(
    line: str,
    left_vis: int,
    original_right_vis: int,
    right_corner_set: frozenset[str],
) -> int:
    """Visual column of the right-corner character, preferring ``hint``."""
    hint_idx = visual_to_str_index(line, original_right_vis)
    if hint_idx < len(line) and line[hint_idx] in right_corner_set:
        return original_right_vis
    best_vis = left_vis
    vis = 0
    for _i, ch in enumerate(line):
        if vis > left_vis and ch in right_corner_set:
            best_vis = vis
        vis += char_visual_width(ch)
    return best_vis


def _skip_visual_border_junk(line: str, start_vis: int, junk: frozenset[str]) -> int:
    """Advance ``start_vis`` past consecutive junk characters."""
    vw = visual_width(line)
    vis = start_vis
    while vis < vw:
        idx = visual_to_str_index(line, vis)
        if idx >= len(line):
            break
        ch = line[idx]
        if ch not in junk:
            break
        vis += char_visual_width(ch)
    return vis


def _pick_horizontal_char_visual(
    line: str, left_vis: int, original_right_vis: int
) -> str:
    """First horizontal fill char strictly between ``left_vis`` and hint."""
    vis = 0
    for _i, ch in enumerate(line):
        if vis <= left_vis:
            vis += char_visual_width(ch)
            continue
        if vis >= original_right_vis:
            break
        if ch in HORIZONTAL_CHARS:
            return ch
        vis += char_visual_width(ch)
    return "─"


def _is_divider_line(line: str, box: Box, original_right: int) -> bool:
    """Whether ``line`` is a horizontal divider (``├──...──┤``) for ``box``.

    Coordinates are visual columns. Divider bodies contain only structural
    characters (no labels / CJK).
    """
    vw = visual_width(line)
    if box.left_col >= vw:
        return False
    lj_idx = visual_to_str_index(line, box.left_col)
    if lj_idx >= len(line) or line[lj_idx] not in LEFT_JUNCTIONS:
        return False

    right_junction_vis: int | None = None
    lo = max(box.left_col + 1, original_right - 2)
    hi_excl = min(vw, original_right + 4)
    vis = 0
    for i, ch in enumerate(line):
        if lo <= vis < hi_excl and ch in RIGHT_JUNCTIONS:
            right_junction_vis = vis
            break
        vis += char_visual_width(ch)
    if right_junction_vis is None:
        return False

    body_start = visual_to_str_index(line, box.left_col + 1)
    body_end = visual_to_str_index(line, right_junction_vis)
    body = line[body_start:body_end]
    allowed = (
        HORIZONTAL_CHARS
        | LEFT_JUNCTIONS
        | RIGHT_JUNCTIONS
        | TOP_JUNCTIONS
        | BOTTOM_JUNCTIONS
        | CROSS_JUNCTIONS
    )
    return all(ch == " " or ch in allowed for ch in body)


def _redraw_divider_line(line: str, box: Box, original_right: int) -> str:
    """Redraw a divider row using the same machinery as a horizontal border."""
    return _redraw_horizontal_border(
        line,
        box,
        original_right,
        left_corner_set=LEFT_JUNCTIONS,
        right_corner_set=RIGHT_JUNCTIONS,
        default_left="├",
        default_right="┤",
        # Cross/top/bottom junctions inside a divider should be preserved.
        keep_junctions=CROSS_JUNCTIONS | TOP_JUNCTIONS | BOTTOM_JUNCTIONS,
    )


# ---------------------------------------------------------------------------
# Content line realignment
# ---------------------------------------------------------------------------


def _realign_content_line(line: str, box: Box, state: _AlignState) -> str:
    """Ensure ``box``'s right border ``│`` lands at ``box.right_col``.

    Strategy:
      1. Locate the current right-border character (string index) for ``box``.
      2. Locate the rightmost meaningful (non-space, non-horizontal) content
         character that precedes that right border.
      3. The cells between the meaningful content and the right border are
         "elastic": they consist of spaces and/or horizontal characters.
         Regenerate them so that the right border lands exactly at
         ``box.right_col``, preserving the original *pattern* — if those
         cells were entirely whitespace we lay down whitespace, if they
         contained a run of horizontals (an arrow stub) we re-emit those
         horizontals.
      4. If no right border is currently present, append one with appropriate
         padding.
    """
    if box.left_col >= visual_width(line):
        return line

    target_vis = box.right_col
    right_str_idx = _find_box_right_border_str_idx(line, box, state)
    # Without a wall anchor we cannot safely rewrite the row — doing so
    # would drop everything after content (including side-by-side siblings).
    if right_str_idx is None:
        return line

    content_end_vis = _find_content_end_visual(
        line, box, state, before_str_idx=right_str_idx
    )

    # The right border itself decides what character to use. ``│`` for the
    # generic case; if the original used ``┤``/``┼``/etc. (e.g. a divider
    # row where horizontals also pass through the cell) we keep that.
    border_char = "│"
    if right_str_idx is not None:
        existing = line[right_str_idx]
        if existing in VERTICAL_BORDER_CHARS:
            border_char = existing

    keep_until_vis = (
        content_end_vis + 1 if content_end_vis is not None else box.left_col + 1
    )
    keep_until_str_idx = visual_to_str_index(line, keep_until_vis)

    # The elastic region between content and the right border. Determine
    # whether it was originally horizontal-dash-shaped or whitespace-shaped
    # by inspecting the characters that were there.
    if right_str_idx is None:
        elastic_segment = line[keep_until_str_idx:]
    else:
        elastic_segment = line[keep_until_str_idx:right_str_idx]
    horizontal_char = _detect_horizontal_in_segment(elastic_segment)

    needed_cells = target_vis - (content_end_vis if content_end_vis is not None else box.left_col) - 1
    if needed_cells < 0:
        needed_cells = 0

    filler = _build_elastic_filler(elastic_segment, horizontal_char, needed_cells)

    # Anything after the old right border lives "after" this box (gap,
    # sibling, or ``←`` callout). When growing into free space, consume only
    # leading elastic cells of that suffix so the gap is not double-counted;
    # never eat callouts or box-drawing characters.
    if right_str_idx is None:
        trailing = ""
    else:
        old_wall_vis = str_index_to_visual(line, right_str_idx)
        trailing = line[right_str_idx + 1 :]
        if target_vis > old_wall_vis:
            trailing = _consume_elastic_prefix(
                trailing, target_vis - old_wall_vis
            )

    new_line = (
        line[:keep_until_str_idx]
        + filler
        + border_char
        + trailing
    )

    new_line = _ensure_left_border(new_line, box)

    return new_line.rstrip() if not trailing.strip() else new_line


def _consume_elastic_prefix(segment: str, cells: int) -> str:
    """Drop up to ``cells`` leading spaces/horizontals; keep callout tails."""
    if cells <= 0 or not segment:
        return segment
    stripped = segment.lstrip(" ")
    if stripped and stripped[0] in {"←", "⬅"}:
        return segment
    vis = 0
    i = 0
    while i < len(segment) and vis < cells:
        ch = segment[i]
        if ch != " " and ch not in HORIZONTAL_CHARS:
            break
        vis += char_visual_width(ch)
        i += 1
    return segment[i:]


def _detect_horizontal_in_segment(segment: str) -> str | None:
    """Return the horizontal char used in ``segment`` if any, else ``None``."""
    for ch in segment:
        if ch in HORIZONTAL_CHARS:
            return ch
    return None


def _build_elastic_filler(
    original: str, horizontal_char: str | None, cells_needed: int
) -> str:
    """Build a replacement for the gap between content and the right border.

    If the original gap used horizontal characters (an arrow stub like
    ``─────``), keep the leading-space + dashes shape. Otherwise we just lay
    down spaces. The total visual width is ``cells_needed``.
    """
    if cells_needed <= 0:
        return ""
    if horizontal_char is None:
        return " " * cells_needed
    # Count leading spaces in the original to preserve "X spaces then dashes"
    # patterns like ``  ──→``.
    leading = 0
    for ch in original:
        if ch == " ":
            leading += 1
        else:
            break
    leading = min(leading, cells_needed)
    return " " * leading + horizontal_char * (cells_needed - leading)


def _find_content_end_visual(
    line: str, box: Box, state: _AlignState, *, before_str_idx: int | None
) -> int | None:
    """Visual column of the rightmost *meaningful* content character.

    Same meaning of "meaningful" as in :func:`_rightmost_content_visual_col`:
    non-space and non-horizontal. Horizontals are treated as elastic — they
    can be trimmed or extended to whatever length the new right column
    requires.

    Characters inside a child box are still meaningful from the parent's
    point of view (the child's borders and corners count). Only the *box's
    own* right border at ``before_str_idx`` is excluded by the loop bound.
    """
    last_vis: int | None = None
    vis = 0
    upper = before_str_idx if before_str_idx is not None else len(line)
    for i, ch in enumerate(line):
        if i >= upper:
            break
        w = char_visual_width(ch)
        cell_right = vis + w - 1
        if ch != " " and ch not in HORIZONTAL_CHARS and vis > box.left_col:
            last_vis = cell_right
        vis += w
    return last_vis


def _ensure_left_border(line: str, box: Box) -> str:
    """Make sure the left border character is present at ``box.left_col``.

    Only fixes the *exact* left-border cell. We don't touch anything outside
    the box's range.
    """
    line_vis_width = visual_width(line)
    if box.left_col >= line_vis_width:
        return line

    str_idx = visual_to_str_index(line, box.left_col)
    if str_idx >= len(line):
        return line
    ch = line[str_idx]
    if ch in ALL_LEFT_BORDER_CHARS:
        return line
    # If it isn't a left-border character (e.g., it's been corrupted),
    # replace it with the canonical ``│``. We don't touch divider rows
    # (``├`` etc.) here because they would already match ALL_LEFT_BORDER_CHARS.
    return line[:str_idx] + "│" + line[str_idx + 1 :]
