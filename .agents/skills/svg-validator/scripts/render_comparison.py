#!/usr/bin/env python3
"""Render a payment icon preview or a comparison for a visible correction."""

import argparse
import base64
import binascii
from decimal import Decimal, ROUND_HALF_UP
import io
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


FONT = '/System/Library/Fonts/Supplemental/Arial.ttf'
BOLD = '/System/Library/Fonts/Supplemental/Arial Bold.ttf'
INK, MUTED, RULE = '#18181B', '#52525B', '#D4D4D8'
NS = 'http://www.w3.org/2000/svg'


def local_name(value):
    return value.rsplit('}', 1)[-1]


def number(value):
    if not re.fullmatch(r'(?:\d+(?:\.\d*)?|\.\d+)(?:px)?', value):
        return None
    result = float(value.removesuffix('px'))
    return result if math.isfinite(result) and result > 0 else None


PNG_DATA_PREFIX = 'data:image/png;base64,'
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def embedded_png(value):
    """Return True for a data:image/png;base64 reference that decodes to a valid PNG."""
    if not value.startswith(PNG_DATA_PREFIX):
        return False
    payload = re.sub(r'\s+', '', value[len(PNG_DATA_PREFIX):])
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('Preview skipped for embedded PNG data that is not valid base64.')
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError('Preview skipped for embedded data that is not a PNG.')
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != 'PNG':
                raise ValueError('Preview skipped for embedded data that is not a PNG.')
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError('Preview skipped for embedded PNG data that cannot be decoded.')
    return True


def inspect_source(path, raw=None):
    """Check render inputs without changing the submitted SVG."""
    if raw is None:
        raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError('Source exceeds the 2 MB preview limit.')
    text = raw.decode('utf-8-sig')
    if re.search(r'<!DOCTYPE|<!ENTITY|<\?xml-stylesheet', text, re.I):
        raise ValueError('Preview skipped for document declarations or external stylesheet instructions.')
    root = ET.fromstring(raw)
    if root.tag != f'{{{NS}}}svg':
        raise ValueError('Preview requires an SVG root in the SVG namespace.')
    for element in root.iter():
        tag = local_name(element.tag)
        if tag in {'script', 'foreignObject', 'animate', 'animateTransform', 'animateMotion', 'set'}:
            raise ValueError(f'Preview skipped for active or foreign content: {tag}.')
        for key, value in element.attrib.items():
            name = local_name(key).lower()
            if name.startswith('on') or name == 'base':
                raise ValueError(f'Preview skipped for active or base attributes: {name}.')
            if name in {'href', 'src'} and not value.startswith('#'):
                # An embedded PNG in <image> is allowed with an advisory; it has no external resource.
                if not (tag == 'image' and name == 'href' and embedded_png(value)):
                    raise ValueError('Preview skipped for nonlocal resource references.')
        css = '\n'.join(value for key, value in element.attrib.items()
                         if not (tag == 'image' and local_name(key).lower() == 'href' and value.startswith(PNG_DATA_PREFIX)))
        if tag == 'style':
            css += '\n' + ''.join(element.itertext())
        css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
        if '\\' in css or re.search(r'@import', css, re.I):
            raise ValueError('Preview skipped for escaped CSS or stylesheet imports.')
        for match in re.finditer(r'url\s*\((.*?)\)', css, re.I | re.S):
            target = match.group(1).strip().strip('"\'')
            if not target.startswith('#'):
                raise ValueError('Preview skipped for external CSS resource references.')
    width, height = number(root.get('width', '')), number(root.get('height', ''))
    actual = width is not None and height is not None
    if not actual:
        width, height = 38, 24
    if width > 4096 or height > 4096:
        raise ValueError('Declared dimensions exceed the preview limit.')
    return raw, width, height, actual


def render(path, width, height, background, output):
    converter = shutil.which('rsvg-convert')
    sandbox = Path('/usr/bin/sandbox-exec')
    if converter is None or not sandbox.exists():
        raise RuntimeError('rsvg-convert and macOS sandbox-exec are required for network-isolated previews.')
    subprocess.run(
        [str(sandbox), '-p', '(version 1)(allow default)(deny network*)', converter,
         '--width', str(width), '--height', str(height), '--background-color', background,
         '--output', str(output), str(path)],
        check=True, capture_output=True, text=True, timeout=20,
    )
    return Image.open(output).convert('RGB')


def fitted_font(draw, value, size, width, bold=False):
    for candidate in range(size, 15, -1):
        font = ImageFont.truetype(BOLD if bold else FONT, candidate)
        if draw.textlength(value, font=font) <= width:
            return font
    raise ValueError(f'Shorten this comparison label to fit: {value}')


def wrapped(draw, value, font, width):
    lines, current = [], ''
    for word in value.split():
        candidate = f'{current} {word}'.strip()
        if draw.textlength(candidate, font=font) <= width:
            current = candidate
        else:
            if not current:
                raise ValueError(f'Unbroken comparison text is too wide: {word}')
            lines.append(current)
            current = word
            if draw.textlength(current, font=font) > width:
                raise ValueError(f'Unbroken comparison text is too wide: {word}')
    if current:
        lines.append(current)
    return lines


def file_size_label(size_bytes):
    if size_bytes is None:
        return 'SVG file size unavailable'
    # 1 KB = 1,024 bytes, as in the repository's CI size test.
    kilobytes = (Decimal(size_bytes) / 1024).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return f'SVG file size: {kilobytes:,.2f} KB ({size_bytes:,} bytes)'


def render_panel(panel, key, base, scratch):
    source = (base / panel['svg']).resolve() if panel.get('svg') else None
    images = {}
    size_bytes = None
    try:
        if source is None:
            raise ValueError(panel.get('unavailable_reason', 'No renderable source was supplied.'))
        original = source.read_bytes()
        size_bytes = len(original)
        original, width, height, actual = inspect_source(source, original)
        zoom = min(13, 494 / width, 312 / height)
        sizes = {'large': (max(1, round(width * zoom)), max(1, round(height * zoom)))}
        if width <= 280 and height <= 40:
            sizes['native'] = (max(1, round(width)), max(1, round(height)))
            smaller = (max(1, round(width * .75)), max(1, round(height * .75)))
            if smaller != sizes['native']:
                sizes['smaller'] = smaller
        for size, (w, h) in sizes.items():
            for theme, background in [('light', '#FFFFFF'), ('dark', '#202124')]:
                name = f'{size}_{theme}'
                images[name] = render(source, w, h, background, scratch / f'{key}-{name}.png')
        if source.read_bytes() != original:
            raise RuntimeError('Source changed during rendering; rerun the review.')
        evidence = {'rendered': True, 'width': width, 'height': height, 'declared_size': actual,
                    'light_zoom': zoom, 'dark_zoom': zoom, 'sizes': sizes}
    except (ValueError, OSError, UnicodeError, ET.ParseError, subprocess.SubprocessError, RuntimeError) as failure:
        images.clear()
        evidence = {'rendered': False, 'reason': str(failure)}
    evidence['size_bytes'] = size_bytes
    return images, evidence


def identical_previews(first, second):
    first_images, first_info = first
    second_images, second_info = second
    if not first_info['rendered'] or not second_info['rendered']:
        return False
    if any(first_info[key] != second_info[key] for key in ('width', 'height', 'declared_size')):
        return False
    return first_images.keys() == second_images.keys() and all(
        picture.size == second_images[key].size and picture.tobytes() == second_images[key].tobytes()
        for key, picture in first_images.items()
    )


def build(spec, base, output):
    requested_mode = spec.get('mode', 'preview' if 'icon' in spec else 'comparison')
    if requested_mode not in {'preview', 'comparison'}:
        raise ValueError('mode must be preview or comparison.')
    keys = ('icon',) if requested_mode == 'preview' else ('before', 'after')
    for key in keys:
        source = spec[key].get('svg')
        if source and (base / source).resolve() == output.resolve():
            raise ValueError('The output cannot overwrite a source SVG.')
    with tempfile.TemporaryDirectory(prefix='payment-icon-preview-', dir='/tmp') as temporary:
        rendered = {key: render_panel(spec[key], key, base, Path(temporary)) for key in keys}
    mode = requested_mode
    collapsed = mode == 'comparison' and identical_previews(rendered['before'], rendered['after'])
    if collapsed:
        mode = 'preview'
        spec = {
            'title': spec.get('preview_title', 'Submitted icon: validation preview'),
            'subtitle': 'Submitted artwork on light and dark backgrounds.',
            'icon': spec['before'],
            'note_title': 'No visual difference at the tested sizes',
            'note': 'The submitted and proposed sources render identically. See the report for source findings.',
            'footer': 'This preview shows the submitted source. Rendering does not determine the validation verdict.',
        }

    canvas = Image.new('RGB', (1280, 1800), '#FAFAFA')
    draw = ImageDraw.Draw(canvas)

    def text(x, y, value, size=22, color=INK, bold=False, width=1184):
        font = fitted_font(draw, value, size, width, bold)
        draw.text((x, y), value, font=font, fill=color)

    def paragraph(x, y, value, size=19, width=576, color=MUTED):
        font = ImageFont.truetype(FONT, size)
        lines = wrapped(draw, value, font, width)
        if len(lines) > 5:
            raise ValueError('Comparison notes must fit within five lines.')
        for index, row in enumerate(lines):
            draw.text((x, y + index * (size + 8)), row, font=font, fill=color)
        return y + max(1, len(lines)) * (size + 8)

    text(48, 34, spec['title'], 38, bold=True)
    text(48, 89, spec['subtitle'], 23, MUTED)
    draw.line((48, 134, 1232, 134), fill=RULE)
    evidence = {'mode': mode, 'requested_mode': requested_mode,
                'panels': {key: value[1] for key, value in rendered.items()}}
    if collapsed:
        evidence['comparison_omitted_reason'] = 'Identical rendered pixels and dimensions at the tested sizes on both backgrounds.'

    def paste_center(picture, left, top, width, height):
        canvas.paste(picture, (left + (width - picture.width) // 2, top + (height - picture.height) // 2))

    if mode == 'preview':
        images, info = rendered['before' if collapsed else 'icon']
        panel = spec['icon']
        for theme, left, label, background in [('light', 48, 'Light background', '#FFFFFF'), ('dark', 656, 'Dark background', '#202124')]:
            text(left, 170, label, 27, bold=True, width=576)
            text(left, 210, file_size_label(info['size_bytes']), 21, MUTED, width=576)
            draw.rounded_rectangle((left, 257, left + 576, 613), radius=12, fill=background, outline=RULE if theme == 'light' else None)
            draw.rounded_rectangle((left, 681, left + 576, 841), radius=12, fill=background, outline=RULE if theme == 'light' else None)
            sample_color = MUTED if theme == 'light' else '#D4D4D8'
            if images:
                paste_center(images[f'large_{theme}'], left, 257, 576, 356)
                text(left, 627, f'Preview scale: {info["light_zoom"]:g}x', 19, MUTED, width=576)
                size_label = 'Actual size' if info['declared_size'] else 'Reference size'
                for size, top, caption in [('native', 691, size_label), ('smaller', 766, 'Smaller preview')]:
                    picture = images.get(f'{size}_{theme}')
                    if picture:
                        text(left + 24, top + 20, f'{caption}: {picture.width} x {picture.height} px', 18, sample_color, width=255)
                        paste_center(picture, left + 288, top, 264, 65)
                    else:
                        fallback = 'See SVG at native size' if size == 'native' else 'See report for smaller-size check'
                        text(left + 24, top + 20, fallback, 18, sample_color, width=528)
            else:
                text(left + 32, 385, 'Preview unavailable', 25, sample_color, width=500)
                paragraph(left + 32, 430, panel.get('unavailable_reason', 'See the report for the source or rendering issue.'), width=500, color=sample_color)
                text(left + 24, 744, 'No appearance inferred.', 19, sample_color, width=528)
        draw.line((48, 877, 1232, 877), fill=RULE)
        text(48, 902, spec.get('note_title', 'Submitted artwork'), 21, bold=True)
        note_bottom = paragraph(48, 936, spec.get('note', 'See the validation report for findings.'), width=1184)
        bottom = paragraph(48, note_bottom + 28, spec['footer'], size=20, width=1184)
        canvas = canvas.crop((0, 0, 1280, bottom + 24))
    else:
        for key, left, color in [('before', 48, '#9F1239'), ('after', 656, '#166534')]:
            panel = spec[key]
            images, info = rendered[key]
            text(left, 160, key.upper(), 19, color, True, 576)
            text(left, 190, panel['heading'], 27, bold=True, width=576)
            text(left, 230, file_size_label(info['size_bytes']), 21, MUTED, width=576)
            draw.rounded_rectangle((left, 274, left + 576, 630), radius=12, fill='#FFFFFF', outline=RULE)
            draw.rounded_rectangle((left, 689, left + 576, 1045), radius=12, fill='#202124')
            if images:
                width, height, actual = info['width'], info['height'], info['declared_size']
                light_zoom, dark_zoom = info['light_zoom'], info['dark_zoom']
                for theme, top, area_height in [('light', 274, 356), ('dark', 689, 356)]:
                    paste_center(images[f'large_{theme}'], left, top, 576, area_height)
                text(left, 644, f'White background  |  {light_zoom:g}x scale', 19, MUTED, width=576)
                text(left, 1058, f'Dark background  |  {dark_zoom:g}x scale', 19, MUTED, width=576)
                size_label = 'Actual size' if actual else 'Reference size'
                text(left, 1101, f'{size_label}: {width:g} x {height:g} px', 19, MUTED, width=240)
                if 'native_light' in images:
                    picture = images['native_light']
                    draw.rectangle((left + 257, 1097, left + 277 + picture.width, 1109 + picture.height), fill='#FFFFFF', outline=RULE)
                    canvas.paste(picture, (left + 267, 1103))
                else:
                    text(left + 336, 1101, 'See SVG at native size', 16, MUTED, width=240)
            else:
                text(left + 32, 402, 'Preview unavailable', 25, MUTED, width=500)
                paragraph(left + 32, 447, panel.get('unavailable_reason', 'See the report for the source or rendering issue.'), width=500)
                text(left + 32, 853, 'Preview unavailable', 25, '#D4D4D8', width=500)
                text(left, 1101, 'No appearance inferred from unrendered source.', 19, MUTED, width=576)

        draw.line((48, 1158, 1232, 1158), fill=RULE)
        bottoms = []
        for key, left in [('before', 48), ('after', 656)]:
            text(left, 1181, spec[key]['note_title'], 21, bold=True, width=576)
            bottoms.append(paragraph(left, 1213, spec[key]['note']))
        footer_top = max(1278, max(bottoms) + 28)
        bottom = paragraph(48, footer_top, spec['footer'], size=20, width=1184)
        canvas = canvas.crop((0, 0, 1280, max(1330, bottom + 24)))
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, optimize=True)
    evidence.update({'output': str(output), 'width': canvas.width, 'height': canvas.height, 'bytes': output.stat().st_size})
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', type=Path, required=True, help='JSON containing preview or comparison mode, source paths, and labels.')
    parser.add_argument('--output', type=Path, required=True, help='Destination PNG file.')
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text())
    evidence = build(spec, args.spec.parent, args.output)
    print(json.dumps(evidence, indent=2))
    return 0 if all(panel['rendered'] for panel in evidence['panels'].values()) else 2


if __name__ == '__main__':
    raise SystemExit(main())
