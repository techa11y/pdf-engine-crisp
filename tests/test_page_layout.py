#!/usr/bin/env python3
"""Page layout (page_layout.py, /page-layout): words, filled cells, pictures and small marks
of one page are read from the file, and the same symbol stored as two pictures (a plain dot
and a dot with a number drawn inside it) gets nearly the same shape.

Run with:  python tests/test_page_layout.py
"""
import logging
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
for k in ("SUPABASE_URL", "SUPABASE_KEY", "PDF_ENGINE_SECRET"):
    os.environ.pop(k, None)
try:
    import commonforms  # noqa: F401
except ImportError:  # heavy ML dependency not needed for this test
    stub = types.ModuleType("commonforms")
    stub.prepare_form = lambda *a, **k: None
    sys.modules["commonforms"] = stub
logging.disable(logging.CRITICAL)

try:
    import pymupdf as mupdf
except ImportError:
    import fitz as mupdf

from page_layout import SHAPE_SIZE, page_layout


def _dot_png(with_hole: bool) -> bytes:
    """A black disc on a transparent background, optionally with a white bar in the middle."""
    n = 64
    pix = mupdf.Pixmap(mupdf.csRGB, mupdf.IRect(0, 0, n, n), True)
    pix.clear_with(0)
    for y in range(n):
        for x in range(n):
            if (x - 31.5) ** 2 + (y - 31.5) ** 2 <= 30 ** 2:
                white = with_hole and 26 <= x <= 37 and 14 <= y <= 50
                v = 255 if white else 0
                pix.set_pixel(x, y, (v, v, v, 255))
    return pix.tobytes("png")


def _fixture() -> bytes:
    doc = mupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(mupdf.Rect(20, 40, 40, 55), color=None, fill=(0.918, 0.6, 0.6))  # pink cell
    page.draw_rect(mupdf.Rect(40, 40, 60, 55), color=None, fill=(0.8, 0.8, 0.8))  # grey cell
    page.insert_text((25, 52), "5", fontsize=9)
    page.insert_text((45, 52), "6", fontsize=9)
    page.insert_text((20, 30), "JULY '27", fontsize=10)
    plain = _dot_png(False)
    page.insert_image(mupdf.Rect(300, 40, 310, 50), stream=plain)  # legend dot
    page.insert_image(mupdf.Rect(62, 41, 74, 53), stream=plain)  # the same picture again
    page.insert_image(mupdf.Rect(80, 41, 92, 53), stream=_dot_png(True))  # a dot with a number
    star = page.new_shape()  # a drawn star in the legend
    pts = [(325, 40), (328, 47), (335, 47), (329, 51), (331, 58), (325, 54), (319, 58), (321, 51), (315, 47), (322, 47)]
    star.draw_polyline(pts + [pts[0]])
    star.finish(color=None, fill=(0, 0, 0), closePath=True)
    star.commit()
    page.draw_line((280, 36), (360, 36), color=(0, 0, 0), width=0.5)  # a legend row rule
    return doc.tobytes()


def _bits(hexs: str) -> list[int]:
    n = SHAPE_SIZE * SHAPE_SIZE
    v = int(hexs, 16)
    return [(v >> (n - 1 - i)) & 1 for i in range(n)]


def _iou(a: str, b: str) -> float:
    x, y = _bits(a), _bits(b)
    inter = sum(1 for p, q in zip(x, y) if p and q)
    union = sum(1 for p, q in zip(x, y) if p or q)
    return inter / union if union else 0.0


def test_layout_reads_words_cells_pictures_marks():
    lay = page_layout(mupdf.open(stream=_fixture(), filetype="pdf"), 0)
    texts = [w["t"] for w in lay["words"]]
    assert "5" in texts and "6" in texts and "JULY" in texts and "'27" in texts, texts
    fills = [s["fill"] for s in lay["shapes"] if s["rect"]]
    assert [0.918, 0.6, 0.6] in fills and [0.8, 0.8, 0.8] in fills, fills
    pics = lay["pictures"]
    assert len(pics) == 3, pics
    legend, again, numbered = sorted(pics, key=lambda p: -p["box"][0])[0], *sorted(pics, key=lambda p: p["box"][0])[:2]
    assert legend["key"] == again["key"], (legend["key"], again["key"])  # the same picture twice
    assert numbered["key"] != legend["key"]
    assert legend["shape"] == again["shape"]
    assert _iou(numbered["shape"], legend["shape"]) > 0.6, _iou(numbered["shape"], legend["shape"])
    marks = lay["marks"]
    assert len(marks) == 1 and marks[0]["shape"], marks
    assert _iou(marks[0]["shape"], legend["shape"]) < _iou(numbered["shape"], legend["shape"])
    assert [280.0, 36.0, 360.0, 36.0] in lay["rules"], lay["rules"]
    assert lay["shapeSize"] == SHAPE_SIZE and lay["width"] == 400 and lay["height"] == 300
    print("ok: words, cell fills, 3 pictures (same key reused, numbered dot ~ dot), 1 drawn star")


def test_endpoint():
    from fastapi.testclient import TestClient
    import main

    client = TestClient(main.app, raise_server_exceptions=False)
    files = {"file": ("a.pdf", _fixture(), "application/pdf")}
    r = client.post("/page-layout", data={"page_index": "0"}, files=files)
    assert r.status_code == 200, (r.status_code, r.text)
    assert len(r.json()["pictures"]) == 3
    r = client.post("/page-layout", data={"page_index": "3"}, files={"file": ("a.pdf", _fixture(), "application/pdf")})
    assert r.status_code == 400 and "out of range" in r.text, (r.status_code, r.text)
    print("ok: /page-layout answers the layout, 400 for a page that does not exist")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
    print(f"\nALL {len(fns)} page_layout tests passed")
