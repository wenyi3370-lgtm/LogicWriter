"""Bounded SVG rasterization and genuine embedded DOCX images.

No external resource, CSS, scripting or file access is accepted. The renderer
receives a small allowlisted SVG, never the user's original unchecked markup.
"""
import math
import re
import struct
from functools import lru_cache
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

TAGS = {"svg", "title", "desc", "g", "rect", "line", "polyline", "polygon", "circle", "ellipse", "path", "text", "tspan"}
ATTRS = {"xmlns", "width", "height", "viewBox", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
         "points", "d", "fill", "stroke", "stroke-width", "font-family", "font-size", "font-weight", "text-anchor",
         "transform", "opacity", "fill-opacity", "stroke-opacity", "dominant-baseline", "dx", "dy", "role"}


def render(svg):
    if not isinstance(svg, str) or len(svg) > 200_000 or re.search(r"<!|<\?", svg):
        raise ValueError("图像过大或包含不允许的 XML 声明")
    return _render(svg)


@lru_cache(maxsize=8)
def _render(svg):
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        raise ValueError("SVG 图像格式无效") from exc
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        raise ValueError("图像必须为 SVG 根节点")
    nodes = list(root.iter())
    if len(nodes) > 3000:
        raise ValueError("SVG 图像节点过多")
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > 30:
            raise ValueError("SVG 图像嵌套超过上限")
        stack.extend((child, depth + 1) for child in node)
    for node in nodes:
        if node.tag.removeprefix("{http://www.w3.org/2000/svg}") not in TAGS:
            raise ValueError("SVG 包含不支持的节点或外部资源")
        for key, value in node.attrib.items():
            if key not in ATTRS or re.search(r"url\s*\(|://|data:|file:|@", value, re.I):
                raise ValueError("SVG 不允许外部资源或可执行属性")
            if len(value) > 30_000:
                raise ValueError("SVG 属性过长")
    try:
        viewbox = list(map(float, root.get("viewBox", "0 0 0 0").replace(",", " ").split()))
        if len(viewbox) != 4 or not all(math.isfinite(v) for v in viewbox):
            raise ValueError("无效的 viewBox")
        width, height = (float(root.get(k, str(viewbox[i]))) for k, i in (("width", 2), ("height", 3)))
    except ValueError as exc:
        raise ValueError("SVG 必须指定像素宽高") from exc
    if not all(math.isfinite(v) and 1 <= v <= 2000 for v in (width, height)):
        raise ValueError("SVG 宽高必须在 1 至 2000 像素内")
    root.set("width", str(width))
    root.set("height", str(height))
    import resvg_py
    # The tree has no links, images, CSS or resource references. resvg's XML
    # parser additionally rejects entities. Limit the output independently.
    png = resvg_py.svg_to_bytes(svg_string=ET.tostring(root, encoding="unicode"))
    if png[:8] != b"\x89PNG\r\n\x1a\n" or len(png) > 8_000_000:
        raise ValueError("图像渲染失败或输出超过上限")
    pixels = struct.unpack(">II", png[16:24])
    if pixels[0] > 2000 or pixels[1] > 2000:
        raise ValueError("渲染图像尺寸超过上限")
    return png, pixels


def drawing(index, dimensions, description=""):
    width, height = dimensions
    scale = min(1, 560 / width)
    cx, cy = int(width * scale * 9525), int(height * scale * 9525)
    return (
        '<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
        f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{10000 + index}" name="Figure{index}" '
        f'descr="{escape(description, {chr(34): "&quot;"})}"/>'
        '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:nvPicPr><pic:cNvPr id="{index}" name="figure{index}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="rIdFigure{index}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
