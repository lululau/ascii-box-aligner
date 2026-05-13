"""ASCII box-drawing diagram aligner for Markdown files.

Aligns the right borders of box-drawing diagrams while:
- Respecting CJK fullwidth characters (each takes 2 visual columns)
- Handling arbitrary levels of nested boxes
- Widening boxes when content overflows
- Preserving content text verbatim
"""

from ascii_box_aligner.aligner import align_text
from ascii_box_aligner.models import Box, visual_width, visual_to_str_index

__all__ = ["align_text", "Box", "visual_width", "visual_to_str_index"]
