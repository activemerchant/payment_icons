#!/usr/bin/env python3
"""Inspect source evidence for the payment icon rubric without rendering or editing."""

import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


SVG_NS = "http://www.w3.org/2000/svg"
OUTER_PATH = "M35 0H3C1.3 0 0 1.3 0 3v18c0 1.7 1.4 3 3 3h32c1.7 0 3-1.3 3-3V3c0-1.7-1.4-3-3-3z"
INNER_PATH = "M35 1c1.1 0 2 .9 2 2v18c0 1.1-.9 2-2 2H3c-1.1 0-2-.9-2-2V3c0-1.1.9-2 2-2h32"
NON_PAINTED = {"title", "desc", "defs", "metadata"}
# Thresholds of the repository's CI test, which counts 1 KB as 1,024 bytes.
SOFT_LIMIT_BYTES = 10 * 1024
HARD_LIMIT_BYTES = 15 * 1024
BLACK = {None, "", "#000", "#000000", "black"}


def pixels(value):
    match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]*)?|\.[0-9]+)(px)?\s*", value or "")
    return float(match.group(1)) if match else None


def border_record(root):
    """Find the border element the CI test accepts: a root path with opacity, or a root rect with stroke-opacity or opacity."""
    for tag, kind in ((f"{{{SVG_NS}}}path", "path"), (f"{{{SVG_NS}}}rect", "rect")):
        for element in root.findall(tag):
            if kind == "path" and "opacity" in element.attrib:
                opacity, color = element.get("opacity"), element.get("fill")
            elif kind == "rect" and ("stroke-opacity" in element.attrib or "opacity" in element.attrib):
                opacity, color = element.get("stroke-opacity") or element.get("opacity"), element.get("stroke")
            else:
                continue
            try:
                opacity_is_07 = abs(float(opacity) - 0.07) <= 0.001
            except ValueError:
                opacity_is_07 = False
            return {"kind": kind, "attributes": dict(element.attrib), "opacity_is_07": opacity_is_07, "black": color in BLACK}
    return None


def local_name(name):
    return name.rsplit("}", 1)[-1]


def element_record(element, index):
    return {
        "index": index,
        "tag": local_name(element.tag),
        "qualified_tag": element.tag,
        "attributes": dict(element.attrib),
    }


def inspect_bytes(raw):
    result = {
        "size_bytes": len(raw),
        "soft_limit_bytes": SOFT_LIMIT_BYTES,
        "hard_limit_bytes": HARD_LIMIT_BYTES,
        "under_soft_limit": len(raw) < SOFT_LIMIT_BYTES,
        "under_hard_limit": len(raw) < HARD_LIMIT_BYTES,
        "xml_parseable": False,
        "limitations": "Source inspection only. Verify geometry, effective styles, references, and visual quality before a verdict.",
    }
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        result["inspection_error"] = f"UTF-8 decoding unavailable: {error}. Inspect the declared encoding before judging the file."
        return result

    # Preserve source content; ignore only one final file terminator for line counting.
    markup = re.sub(r"(?:\r\n|\r|\n)\Z", "", text)
    result["physical_markup_lines"] = len(re.split(r"\r\n|\r|\n", markup)) if markup else 0
    result["single_line"] = bool(markup) and not re.search(r"[\r\n]", markup)
    result["trailing_line_terminator"] = markup != text
    result["raw_base64_marker"] = bool(re.search(r"base64", text, re.I))
    result["external_stylesheet_instruction"] = bool(re.search(r"<\?xml-stylesheet\b", text, re.I))

    # Entity declarations require a separate review; never expand submitted entities.
    if re.search(r"<!ENTITY\b", text, re.I):
        result["inspection_error"] = "Entity declaration found. Parsing skipped; inspect the source without expanding entities."
        return result

    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=False, insert_pis=False))
        root = ET.fromstring(raw, parser=parser)
        namespaces = []
        for event, value in ET.iterparse(BytesIO(raw), events=("start-ns", "start")):
            if event == "start":
                break
            namespaces.append(value)
    except ET.ParseError as error:
        result["xml_error"] = str(error)
        return result

    result["xml_parseable"] = True
    result["root"] = element_record(root, 0)
    result["root_has_required_default_namespace"] = ("", SVG_NS) in namespaces
    result["dimensions_are_38_by_24"] = pixels(root.get("width")) == 38 and pixels(root.get("height")) == 24
    result["viewbox_is_0_0_38_24"] = root.get("viewBox") == "0 0 38 24"
    first_child = next(iter(root), None)
    result["title_is_first_child"] = first_child is not None and first_child.tag == f"{{{SVG_NS}}}title"
    elements = list(root.iter())
    indices = {element: index for index, element in enumerate(elements)}
    result["element_counts"] = dict(sorted(Counter(local_name(element.tag) for element in elements).items()))
    result["titles"] = [
        {"id": element.get("id"), "text": "".join(element.itertext()), "direct_child": element in list(root)}
        for element in elements if element.tag == f"{{{SVG_NS}}}title"
    ]
    ids = [element.get("id") for element in elements if "id" in element.attrib]
    result["ids"] = ids
    result["duplicate_ids"] = [value for value, count in Counter(ids).items() if count > 1]
    result["ids_without_pi_prefix"] = [value for value in ids if not value.startswith("pi-")]
    result["border_element"] = border_record(root)

    painted = [element for element in root if local_name(element.tag) not in NON_PAINTED]
    result["root_children"] = [element_record(element, indices[element]) for element in root]
    result["first_two_painted_root_elements"] = [element_record(element, indices[element]) for element in painted[:2]]
    outer = painted[0] if painted else None
    inner = painted[1] if len(painted) > 1 else None
    result["border_template_attributes"] = {
        "first_is_outer_path": outer is not None and outer.tag == f"{{{SVG_NS}}}path" and outer.get("d") == OUTER_PATH,
        "first_has_literal_opacity_dot07": outer is not None and outer.get("opacity") == ".07",
        "second_is_inner_path": inner is not None and inner.tag == f"{{{SVG_NS}}}path" and inner.get("d") == INNER_PATH,
        "second_has_fill_attribute": inner is not None and bool(inner.get("fill", "").strip()),
    }
    result["style_elements"] = [element_record(element, indices[element]) for element in elements if local_name(element.tag) == "style"]
    result["class_attributes"] = []
    result["inline_styles"] = []
    result["references"] = []
    result["media_or_active_elements"] = []
    media_names = {"image", "feImage", "foreignObject", "font", "font-face", "script", "iframe", "audio", "video", "animate", "set", "animateTransform", "animateMotion"}
    for element in elements:
        index = indices[element]
        if local_name(element.tag) in media_names:
            result["media_or_active_elements"].append(element_record(element, index))
        for key, value in element.attrib.items():
            attr = local_name(key)
            entry = {"index": index, "element": local_name(element.tag), "attribute": key, "value": value}
            if attr == "class":
                result["class_attributes"].append(entry)
            if attr == "style":
                result["inline_styles"].append(entry)
            if attr in {"href", "src", "aria-labelledby", "aria-describedby"} or re.search(r"url\s*\(", value, re.I):
                result["references"].append(entry)
    result["images"] = []
    for element in elements:
        if local_name(element.tag) in {"image", "img"}:
            href = element.get("href") or element.get("{http://www.w3.org/1999/xlink}href") or ""
            result["images"].append({"index": indices[element], "href_start": href[:40], "base64_png": href.startswith("data:image/png;base64")})
    result["decoded_base64_marker"] = any(
        re.search("base64", value, re.I)
        for element in elements for value in [*element.attrib.values(), element.text or "", element.tail or ""]
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="SVG file to inspect, or - for unchanged stdin bytes")
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
    except OSError as error:
        print(json.dumps({"inspection_error": str(error)}))
        return 2
    result = inspect_bytes(raw)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["xml_parseable"] else 2


if __name__ == "__main__":
    sys.exit(main())
