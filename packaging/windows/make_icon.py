"""Render the app's SVG into the Windows icon with the project's PyMuPDF."""

import struct
from pathlib import Path
from xml.etree import ElementTree

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
SVG = ROOT / "frontend/public/favicon.svg"
ICO = ROOT / "backend/cmd/desktop/icon.ico"
SIZES = (16, 20, 24, 28, 32, 40, 48, 64, 96, 128, 256)


def render(size):
    # MuPDF doesn't apply the SVG's media query. Match its small-size variant.
    svg = ElementTree.parse(SVG).getroot()
    if size <= 36:
        svg.remove(svg.find("*[@id='detail']"))
    with pymupdf.open(stream=ElementTree.tostring(svg), filetype="svg") as doc:
        page = doc[0]
        scale = 4 * size / page.rect.width
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
        pixels.shrink(2)
        return pixels.tobytes("png")


def make_icon():
    # ICONDIR, then one 16-byte ICONDIRENTRY per PNG. A zero dimension means 256.
    directory = bytearray(struct.pack("<HHH", 0, 1, len(SIZES)))
    offset = 6 + 16 * len(SIZES)
    images = bytearray()
    for size in SIZES:
        data = render(size)
        side = size % 256
        directory.extend(
            struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        )
        images.extend(data)
        offset += len(data)
    return directory + images


if __name__ == "__main__":
    ICO.write_bytes(make_icon())
