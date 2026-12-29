"""Group OCR words into full-width visual rows."""
from __future__ import annotations

from statistics import median

from ..model import Line, Word


def build_lines(chunks: list[list[Word]]) -> list[Line]:
    """`chunks` are the lines reported by the OCR engine, which may split one visual row into pieces.

    Pieces are joined when they overlap vertically by more than half of the smaller height and do not
    overlap horizontally.
    """
    rows: list[list[Word]] = []
    boxes: list[tuple[float, float]] = []    # vertical extent, from median word top/bottom
    for chunk in sorted((c for c in chunks if c), key=lambda c: median(w.y0 + w.y1 for w in c)):
        top, bot = median(w.y0 for w in chunk), median(w.y1 for w in chunk)
        for i in range(len(rows) - 1, max(-1, len(rows) - 6), -1):
            t, b = boxes[i]
            overlap = min(bot, b) - max(top, t)
            clash = any(w.x0 < v.x1 and v.x0 < w.x1 for w in chunk for v in rows[i])
            if overlap > 0.5 * min(bot - top, b - t) and not clash:
                rows[i] += chunk
                break
        else:
            rows.append(list(chunk))
            boxes.append((top, bot))
    return [Line(sorted(r, key=lambda w: w.x0)) for r in rows]
