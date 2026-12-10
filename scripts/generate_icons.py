#!/usr/bin/env python3
"""Optional bootstrap: render assets/icon-source.svg into starter icons.

The source SVG either embeds a PNG as a base64 data URI (copied through
unchanged) or describes 64x64 vector shapes that are rasterized. Committed
Resources/logo.png and logo.svg are the source of truth and may be custom
artwork. This helper only creates icons that are missing; it never overwrites
existing files. Validate committed icons with validate_icons.py.
"""
import argparse
import base64
import json
from pathlib import Path
import struct
import sys
import xml.etree.ElementTree as ET
import zlib

ROOT = Path(__file__).resolve().parents[1]


def chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff)


def inside_polygon(x, y, points):
    inside = False
    previous = points[-1]
    for current in points:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
        previous = current
    return inside


def render(source):
    svg = ET.fromstring(source)
    if svg.attrib.get("viewBox") != "0 0 64 64":
        raise ValueError("icon renderer requires the 64x64 viewBox")
    for element in svg:
        if element.tag.rsplit("}", 1)[-1] == "image":
            href = (element.attrib.get("{http://www.w3.org/1999/xlink}href")
                    or element.attrib.get("href") or "")
            prefix = "data:image/png;base64,"
            if not href.startswith(prefix):
                raise ValueError("icon image must embed a base64 PNG data URI")
            png = base64.b64decode(href[len(prefix):])
            if (png[:8] != b"\x89PNG\r\n\x1a\n" or len(png) < 33
                    or png[12:16] != b"IHDR"
                    or struct.unpack(">IIBBBBB", png[16:29]) != (512, 512, 8, 6, 0, 0, 0)):
                raise ValueError("embedded icon PNG must be a non-interlaced 512x512 8-bit RGBA PNG")
            return png
    shapes = []
    for element in svg:
        kind = element.tag.rsplit("}", 1)[-1]
        color = element.attrib["fill"]
        if len(color) != 7 or not color.startswith("#"):
            raise ValueError("icon fills must be six-digit hex colors")
        rgba = bytes.fromhex(color[1:]) + b"\xff"
        if kind == "rect":
            data = tuple(float(element.attrib[key]) for key in ("x", "y", "width", "height"))
        elif kind == "polygon":
            data = [tuple(float(c) for c in p.split(",")) for p in element.attrib["points"].split()]
        else:
            raise ValueError("unsupported SVG element: " + kind)
        shapes.append((kind, data, rgba))
    rows = bytearray()
    for py in range(512):
        rows.append(0)
        y = (py + 0.5) / 8
        for px in range(512):
            x = (px + 0.5) / 8
            color = b"\0\0\0\0"
            for kind, data, rgba in shapes:
                if kind == "rect":
                    left, top, width, height = data
                    hit = left <= x < left + width and top <= y < top + height
                else:
                    hit = inside_polygon(x, y, data)
                if hit:
                    color = rgba
            rows.extend(color)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 512, 512, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
            + chunk(b"IEND", b""))


def generate(root):
    root = Path(root)
    config = json.loads((root / "template.json").read_text())
    directory = root / "component" / config["repository"] / "Resources"
    targets = [directory / "logo.png", directory / "logo.svg"]
    existing = [str(path) for path in targets if path.exists()]
    if existing:
        raise ValueError("refusing to overwrite existing icons: " + ", ".join(existing))
    source = (root / "assets" / "icon-source.svg").read_bytes()
    png = render(source)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="64" height="64" viewport-fill-opacity="0">\n'
           '  <image x="0" y="0" width="64" height="64" xlink:href="data:image/png;base64,'
           + base64.b64encode(png).decode("ascii") + '"/>\n</svg>\n').encode("ascii")
    directory.mkdir(parents=True, exist_ok=True)
    for path, content in zip(targets, (png, svg)):
        with open(path, "xb") as handle:
            handle.write(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        generate(args.root)
    except (ValueError, OSError, ET.ParseError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
