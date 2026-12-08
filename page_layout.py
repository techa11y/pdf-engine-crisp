"""Exact layout of one page of an original PDF: words, filled shapes, pictures, small marks and ruled lines.

Used by the worker to read pages whose meaning is in colours and symbols (school
calendars, 2026-12-08): a cell's colour is the fill of the shape under it, a
symbol is a picture or a small drawing over it. Everything here is read from the
file; nothing is guessed. Boxes are PDF points, top-left origin (PyMuPDF page
space).

Each picture and mark carries `shape`: its outline cropped to its own extent and
resampled to SHAPE_SIZE x SHAPE_SIZE, as hex bits. The same symbol stored twice
(a black dot, and a black dot with a date drawn inside it) has nearly the same
shape, so the worker can match it to the legend without a model.
"""

from __future__ import annotations

import fitz  # PyMuPDF

SHAPE_SIZE = 24
_WORK = 96  # resample big pictures to this before reading their outline
MAX_WORDS = 20000
MAX_SHAPES = 20000
MAX_PICTURES = 2000
MAX_MARKS = 2000
MAX_RULES = 20000
RULE_MIN_PT = 4.0
MARK_MIN_PT = 3.0
MARK_MAX_PT = 30.0


def _rgb(color) -> list[float] | None:
    if color is None:
        return None
    if isinstance(color, (int, float)):
        return [round(float(color), 4)] * 3
    vals = [round(float(c), 4) for c in color]
    if len(vals) == 1:
        return vals * 3
    if len(vals) == 3:
        return vals
    if len(vals) == 4:  # CMYK
        c, m, y, k = vals
        return [round((1 - c) * (1 - k), 4), round((1 - m) * (1 - k), 4), round((1 - y) * (1 - k), 4)]
    return None


def _box(r) -> list[float]:
    return [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)]


def shape_bits(width: int, height: int, on) -> str | None:
    """Outline of `on(x, y)` cropped to its own extent, resampled to SHAPE_SIZE², as hex."""
    rows = [y for y in range(height) if any(on(x, y) for x in range(width))]
    if not rows:
        return None
    cols = [x for x in range(width) if any(on(x, y) for y in rows)]
    y0, y1, x0, x1 = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
    n = SHAPE_SIZE
    bits = 0
    for r in range(n):
        sy = y0 + int((r + 0.5) * (y1 - y0) / n)
        for c in range(n):
            sx = x0 + int((c + 0.5) * (x1 - x0) / n)
            bits = (bits << 1) | (1 if on(sx, sy) else 0)
    return format(bits, f"0{n * n // 4}x")


def _gray_pixmap(pix: "fitz.Pixmap") -> "fitz.Pixmap":
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.n != 1:
        pix = fitz.Pixmap(fitz.csGRAY, pix)
    return pix


def _picture_shape(doc: "fitz.Document", xref: int) -> str | None:
    try:
        smask = doc.xref_get_key(xref, "SMask")
        if smask[0] == "xref":
            mask = fitz.Pixmap(doc, int(smask[1].split()[0]))
            mask = fitz.Pixmap(_gray_pixmap(mask), _WORK, _WORK, None)
            s = mask.samples
            return shape_bits(mask.width, mask.height, lambda x, y: s[y * mask.width + x] > 127)
        pix = fitz.Pixmap(_gray_pixmap(fitz.Pixmap(doc, xref)), _WORK, _WORK, None)
        s = pix.samples
        return shape_bits(pix.width, pix.height, lambda x, y: s[y * pix.width + x] < 128)
    except Exception:
        return None


def _region_shape(page: "fitz.Page", rect: "fitz.Rect") -> str | None:
    if rect.is_empty or rect.width <= 0 or rect.height <= 0:
        return None
    try:
        pix = page.get_pixmap(
            matrix=fitz.Matrix(_WORK / rect.width, _WORK / rect.height),
            clip=rect, colorspace=fitz.csGRAY, alpha=False,
        )
    except Exception:
        return None
    s = pix.samples
    return shape_bits(pix.width, pix.height, lambda x, y: s[y * pix.width + x] < 128)


def page_layout(doc: "fitz.Document", page_index: int) -> dict:
    page = doc[page_index]
    words = [
        {"t": w[4], "box": [round(w[0], 2), round(w[1], 2), round(w[2], 2), round(w[3], 2)]}
        for w in page.get_text("words")[:MAX_WORDS]
    ]

    shapes = []
    marks = []
    rules = []
    for d in page.get_drawings():
        if d.get("color") is not None and len(rules) < MAX_RULES:
            for item in d.get("items") or []:
                if item[0] == "l":
                    a, b = item[1], item[2]
                    segs = [(a.x, a.y, b.x, b.y)]
                elif item[0] == "re":
                    r = item[1]
                    segs = [(r.x0, r.y0, r.x1, r.y0), (r.x0, r.y1, r.x1, r.y1), (r.x0, r.y0, r.x0, r.y1), (r.x1, r.y0, r.x1, r.y1)]
                else:
                    continue
                for x0, y0, x1, y1 in segs:
                    horizontal = abs(y1 - y0) < 0.5 and abs(x1 - x0) >= RULE_MIN_PT
                    vertical = abs(x1 - x0) < 0.5 and abs(y1 - y0) >= RULE_MIN_PT
                    if horizontal or vertical:
                        rules.append([round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2)])
        fill = _rgb(d.get("fill"))
        if fill is None:
            continue
        rect = d["rect"]
        items = d.get("items") or []
        is_rect = len(items) == 1 and items[0][0] in ("re", "qu")
        if len(shapes) < MAX_SHAPES:
            shapes.append({"box": _box(rect), "fill": fill, "rect": is_rect})
        small = MARK_MIN_PT <= rect.width <= MARK_MAX_PT and MARK_MIN_PT <= rect.height <= MARK_MAX_PT
        if not is_rect and small and len(marks) < MAX_MARKS:
            marks.append({"box": _box(rect), "fill": fill, "shape": _region_shape(page, rect)})

    pictures = []
    shape_by_xref: dict[int, str | None] = {}
    for info in page.get_image_info(xrefs=True)[:MAX_PICTURES]:
        rect = fitz.Rect(info["bbox"]) & page.rect
        if rect.is_empty:
            continue
        xref = int(info.get("xref") or 0)
        if xref:
            if xref not in shape_by_xref:
                shape_by_xref[xref] = _picture_shape(doc, xref)
            shape = shape_by_xref[xref]
            key = f"x{xref}"
        else:
            shape = _region_shape(page, rect)
            key = None
        pictures.append({"box": _box(rect), "key": key, "shape": shape})

    return {
        "page": page_index,
        "width": round(page.rect.width, 2),
        "height": round(page.rect.height, 2),
        "words": words,
        "shapes": shapes,
        "pictures": pictures,
        "marks": marks,
        "rules": rules[:MAX_RULES],
        "shapeSize": SHAPE_SIZE,
    }
