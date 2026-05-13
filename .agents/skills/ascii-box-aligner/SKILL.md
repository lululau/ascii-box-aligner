---
name: ascii-box-aligner
description: Align ASCII / Unicode box-drawing diagrams inside Markdown fenced code blocks. Use whenever diagrams use ─ │ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼ (or heavy/double variants), especially with CJK text or nested boxes — run uvx ascii-box-aligner and iterate until output looks correct.
allowed-tools: Bash, Read, Write, Edit
---

# ASCII Box Aligner (Markdown)

This skill aligns box-drawing diagrams **inside fenced Markdown code blocks** using **`uvx ascii-box-aligner`**. The tool adjusts right borders and elastic horizontal segments so nested and sibling boxes line up visually; it respects **full-width CJK** (two terminal columns per character) and processes **inner boxes before outer boxes**.

Diagram lines **outside** ` ```…``` ` fences are never modified.

## When to Use

**IMPORTANT**: Use this skill whenever you **create or edit** content that includes ASCII / Unicode box diagrams in Markdown, especially when:

- Lines drift to different **visual widths** after edits or pasted CJK.
- Nested boxes need **consistent right `│`** columns.
- You moved labels inside boxes and borders no longer close cleanly in the terminal.

Do **not** expect the aligner to validate arbitrary “forbidden” Unicode (for example extra-wide arrows); it **aligns** known box patterns. Prefer safe box-drawing code points (see below).

## Tool invocation (canonical)

All commands in this skill use:

```bash
uvx ascii-box-aligner …
```

Examples:

```bash
# Preview aligned Markdown on stdout
uvx ascii-box-aligner notes.md

# Read from stdin
cat notes.md | uvx ascii-box-aligner

# Rewrite files in place
uvx ascii-box-aligner -w notes.md chapter.md
```

**Notes**

- `-w` / `--write` requires real file paths (not stdin `-`).
- Exit code `0` on success; non-zero if a path cannot be read or written.

## What the aligner changes

Roughly, inside each fenced block the tool:

1. Detects rectangles anchored by corners (`┌…┐` / `└…┘`, junction-start variants where applicable).
2. Builds a **parent/child tree** and aligns **deepest boxes first**.
3. For each box: widens only when **meaningful** content (non-space, non-elastic horizontal line) needs room; stretches or trims spaces / `─`-style segments between content and the right border.
4. Redraws top/bottom borders when safe; labelled borders may only get elastic closure adjustments.

Anything **outside** fenced blocks is copied through unchanged.

## Workflow

### Step 1: Put the diagram in a fenced block

Diagrams must live between Markdown code fences:

````markdown
## Diagram

```
┌──────────┐
│ 示例      │
└──────────┘
```
````

If the diagram is not fenced yet, wrap it (language tag empty or `text` is fine).

### Step 2: Run the aligner

From any directory containing the Markdown file:

```bash
uvx ascii-box-aligner path/to/doc.md
```

Inspect stdout. When satisfied:

```bash
uvx ascii-box-aligner -w path/to/doc.md
```

### Step 3: Review visually

Open the file in a **monospace** editor or terminal preview:

- Outer and inner **`│`** columns should meet expected vertical guides.
- **CJK** cells occupy **two** columns — width counts differ from raw character count.

### Step 4: Iterate

If something still looks wrong after alignment:

- Check the diagram is fully inside **one** fenced block per contiguous diagram (multiple blocks are each handled separately).
- Avoid extremely wide ambiguous symbols that fonts render unpredictably (see “Characters to AVOID”).
- Edit content, then run **`uvx ascii-box-aligner`** again.

## Working with mixed-content Markdown

The tool is **file-oriented** and **fence-aware**:

1. You **do not** need to extract diagrams to temporary files for basic use — pass the whole `.md` file.
2. Only the **contents of ` ```…``` ` blocks** are rewritten; headings, lists, and unfenced text stay as-is.
3. If you maintain **multiple diagrams** in one file, each fenced block is aligned independently — re-run once after editing any block.

**Do not** manually strip or re-add fence lines when pasting aligned output from stdout; prefer **`-w`** on the original file or replace the **entire** fenced **inner** region in one edit.

## Example session

```bash
$ uvx ascii-box-aligner notes.md | head -n 40
# … aligned fenced block(s) printed …

$ uvx ascii-box-aligner -w notes.md
# file updated when diffs exist
```

## Safe box-drawing characters

Prefer these for reliable rendering in monospace:

```
Single line:  ─ │ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼
Double line:  ═ ║ ╔ ╗ ╚ ╝ ╠ ╣ ╦ ╩ ╬
Heavy line:   ━ ┃ ┏ ┓ ┗ ┛
```

## Characters to AVOID (alignment hazards)

Wide or font-dependent symbols often break column math next to fixed box grids:

```
Risky:  ⟶ ⟵ ⟹ ⟸  (often much wider than one cell)
Risky:  emoji, combining marks used as “arrows”
```

Prefer ASCII or box-drawing arrows inside diagrams, for example `──→`, `->`, or accept width risk if you use plain Unicode arrows.

## Tips

1. **Fences first** — unfenced diagrams are ignored.
2. **Monospace truth** — always eyeball in a fixed-pitch face; proportional fonts lie.
3. **CJK** — expect two columns per typical Chinese character; the tool uses the same rule.
4. **Nested boxes** — aligner order is automatic; edit inner content, re-run **`uvx ascii-box-aligner`**.
5. **Pipelines** — `cat doc.md | uvx ascii-box-aligner > aligned.md` is valid when you must not touch the original.

## Optional: library use

Python code can call `align_text` from the installed package **`ascii-box-aligner`** (`from ascii_box_aligner import align_text`). For agent workflows in this skill, prefer the CLI:

```bash
uvx ascii-box-aligner …
```
