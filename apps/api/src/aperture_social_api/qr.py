"""QR codes, and the team's own mark in the middle of them.

A plain code is drawn by segno as before. With a mark, the squares under the
middle are left out and the mark is drawn there, and the code is made at the
highest error correction (H, which can lose about 30%) so it still reads.

The mark is an SVG a person gives. An SVG can carry scripts and fetch other
files, and the code is served from the app's own address, so only plain shapes
are kept: anything else is refused or dropped before it is stored."""

import io
import math
import re
from xml.etree import ElementTree as ET

import segno

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)

MAX_MARK = 60_000  # characters
BORDER = 4  # the white margin a reader needs, in squares
SCALE = 10
SIZES = (0.15, 0.40)  # the mark's longer side as a share of the code's
DEFAULT_SIZE = 0.24
PADS = ("round", "square")
MAX_COVER = 0.15  # of the code's squares; more and prints stop reading

_SHAPES = {"g", "path", "circle", "ellipse", "rect", "line", "polyline", "polygon", "defs", "clipPath"}
_DROPPED = {"title", "desc", "metadata"}
_ATTRS = {
    "id", "d", "points", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width", "height",
    "transform", "fill", "stroke", "stroke-width", "stroke-linejoin", "stroke-linecap", "stroke-miterlimit",
    "stroke-dasharray", "stroke-dashoffset", "fill-rule", "clip-rule", "opacity", "fill-opacity",
    "stroke-opacity", "clip-path", "clipPathUnits", "style",
}  # fmt: skip
_OWN_REF = re.compile(r"url\(#[\w.-]+\)")
_UNSAFE = re.compile(r"url\(|@|\\|expression|javascript:|<|&", re.I)
_NUMBER = r"-?\d*\.?\d+(?:e-?\d+)?"
_VIEWBOX = re.compile(rf"^\s*({_NUMBER})[\s,]+({_NUMBER})[\s,]+({_NUMBER})[\s,]+({_NUMBER})\s*$", re.I)
_LENGTH = re.compile(rf"^\s*({_NUMBER})(?:px)?\s*$", re.I)


class BadMark(ValueError):
    """The SVG cannot be used as a mark. The message says what to change."""


def _local(name: str) -> tuple[str, str]:
    return (name[1:].split("}", 1)[0], name.split("}", 1)[1]) if name.startswith("{") else ("", name)


def _safe(value: str) -> bool:
    return not _UNSAFE.search(_OWN_REF.sub("", value))


def _clean(source: ET.Element) -> ET.Element | None:
    space, tag = _local(source.tag)
    if space != SVG or tag in _DROPPED:
        return None  # an editor's own notes: left out
    if tag not in _SHAPES:
        raise BadMark(
            f"A mark is plain shapes only, and this file has <{tag}>. In the drawing program, "
            "turn text into outlines, flatten gradients and effects, and export again."
        )
    out = ET.Element(f"{{{SVG}}}{tag}")
    for name, value in source.attrib.items():
        if name in _ATTRS and _safe(value):
            out.set(name, value)
    for child in source:
        if (kept := _clean(child)) is not None:
            out.append(kept)
    return out


def clean_mark(text: str) -> str:
    """The SVG with only its shapes kept, as it is stored. Raises BadMark."""
    text = text.strip()
    if not text:
        raise BadMark("Give the mark as an SVG file")
    if len(text) > MAX_MARK:
        raise BadMark(f"The mark is too large: keep it under {MAX_MARK // 1000} KB. A simple shape reads best")
    if re.search(r"<!(DOCTYPE|ENTITY)", text, re.I):
        raise BadMark("Remove the DOCTYPE line from the SVG and try again")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise BadMark("That is not a readable SVG file") from exc
    if _local(root.tag) != (SVG, "svg"):
        raise BadMark("That is not an SVG file")

    box = _VIEWBOX.match(root.get("viewBox", ""))
    if box:
        x, y, w, h = (float(n) for n in box.groups())
    else:
        width, height = (_LENGTH.match(root.get(side, "")) for side in ("width", "height"))
        if not (width and height):
            raise BadMark("The SVG needs a viewBox, or a width and height in pixels")
        x, y, w, h = 0.0, 0.0, float(width.group(1)), float(height.group(1))
    if not (w > 0 and h > 0 and 0.25 <= w / h <= 4):
        raise BadMark("The mark must be no more than four times as wide as it is tall, or the reverse")

    out = ET.Element(f"{{{SVG}}}svg", {"viewBox": f"{x:g} {y:g} {w:g} {h:g}"})
    for child in root:
        if (kept := _clean(child)) is not None:
            out.append(kept)
    if not any(_local(e.tag)[1] not in ("svg", "g", "defs", "clipPath") for e in out.iter()):
        raise BadMark("The SVG has no shapes in it")
    return ET.tostring(out, encoding="unicode")


def plain(text: str, kind: str) -> bytes:
    """A code with nothing in the middle. Error correction M: survives a creased print."""
    code = segno.make(text, error="m", micro=False)
    out = io.BytesIO()
    if kind == "svg":
        code.save(out, kind="svg", scale=SCALE, border=BORDER, xmldecl=False, nl=False)
    else:
        code.save(out, kind="png", scale=SCALE * 2, border=BORDER)
    return out.getvalue()


def marked(text: str, mark: str, size: float = DEFAULT_SIZE, pad: str = "round") -> bytes:
    """A code as SVG with the mark in the middle. `mark` is what clean_mark returned."""
    root = ET.fromstring(mark)
    bx, by, bw, bh = (float(n) for n in root.get("viewBox").split())
    rows = [bytes(row) for row in segno.make(text, error="h", micro=False, boost_error=False).matrix]
    n = len(rows)

    # The mark's width and height in squares: `size` is its longer side as a
    # share of the code's, shrunk if the hole would hide too much.
    longer = n * min(max(size, SIZES[0]), SIZES[1])
    width, height = (longer, longer * bh / bw) if bw >= bh else (longer * bw / bh, longer)
    shape = math.pi / 4 if pad == "round" else 1.0
    while (math.ceil(width + 2) * math.ceil(height + 2) * shape) / (n * n) > MAX_COVER:
        width, height = width * 0.95, height * 0.95

    # The hole: the mark and one square of white around it, on whole squares.
    hole_w, hole_h = math.ceil(width + 2), math.ceil(height + 2)
    left, top = (n - hole_w) // 2, (n - hole_h) // 2
    mid_x, mid_y = left + hole_w / 2, top + hole_h / 2

    def cleared(row: int, col: int) -> bool:
        if pad == "round":
            dx, dy = (col + 0.5 - mid_x) / (hole_w / 2), (row + 0.5 - mid_y) / (hole_h / 2)
            return dx * dx + dy * dy <= 1
        return left <= col < left + hole_w and top <= row < top + hole_h

    path = []
    for r, row in enumerate(rows):
        c = 0
        while c < n:
            if not row[c] or cleared(r, c):
                c += 1
                continue
            start = c
            while c < n and row[c] and not cleared(r, c):
                c += 1
            path.append(f"M{start + BORDER} {r + BORDER}h{c - start}v1h-{c - start}z")

    side = n + BORDER * 2
    svg = ET.Element(
        f"{{{SVG}}}svg",
        {"width": str(side * SCALE), "height": str(side * SCALE), "viewBox": f"0 0 {side} {side}"},
    )
    ET.SubElement(svg, f"{{{SVG}}}path", {"fill": "#000", "d": "".join(path)})
    inner = ET.SubElement(
        svg,
        f"{{{SVG}}}svg",
        {
            "x": f"{BORDER + mid_x - width / 2:.3f}",
            "y": f"{BORDER + mid_y - height / 2:.3f}",
            "width": f"{width:.3f}",
            "height": f"{height:.3f}",
            "viewBox": f"{bx:g} {by:g} {bw:g} {bh:g}",
        },
    )
    inner.extend(list(root))
    return ET.tostring(svg, encoding="utf-8")
