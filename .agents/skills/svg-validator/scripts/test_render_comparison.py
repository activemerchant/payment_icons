"""Exercise layout selection with real local SVG renders."""

import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

from render_comparison import build, inspect_source


SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="38" height="24" viewBox="0 0 38 24"><title>Example</title><path fill="#3d434c" d="M1 1H37V23H1Z"/></svg>'


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='svg-layout-test-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'submitted.svg'
        self.source.write_text(SVG)

    def comparison(self, proposed):
        (self.base / 'recommended.svg').write_text(proposed)
        return {
            'title': 'Example: proposed correction', 'subtitle': 'Review the required change.',
            'before': {'svg': 'submitted.svg', 'heading': 'Submitted icon', 'note_title': 'Source', 'note': 'Current artwork.'},
            'after': {'svg': 'recommended.svg', 'heading': 'Proposed correction', 'note_title': 'Correction', 'note': 'See report.'},
            'footer': 'Proposed correction only.',
        }

    def test_preview_has_both_backgrounds_at_three_sizes(self):
        source_bytes = (SVG.replace('Example', 'Exámple') + '\r\n').encode('utf-8')
        self.source.write_bytes(source_bytes)
        result = build({'mode': 'preview', 'title': 'Example', 'subtitle': 'Submitted artwork.',
                        'icon': {'svg': 'submitted.svg'}, 'footer': 'See report.'}, self.base, self.base / 'preview.png')
        self.assertEqual(result['mode'], 'preview')
        self.assertEqual(set(result['panels']), {'icon'})
        self.assertEqual(result['panels']['icon']['size_bytes'], len(source_bytes))
        self.assertEqual(result['panels']['icon']['sizes'], {'large': (494, 312), 'native': (38, 24), 'smaller': (28, 18)})
        with Image.open(self.base / 'preview.png') as image:
            self.assertEqual(image.getpixel((60, 286)), (255, 255, 255))
            self.assertEqual(image.getpixel((668, 286)), (32, 33, 36))
        self.assertEqual(self.source.read_bytes(), source_bytes)

    def test_legacy_identical_sources_collapse(self):
        result = build(self.comparison(SVG), self.base, self.base / 'preview.png')
        self.assertEqual(result['mode'], 'preview')
        self.assertIn('comparison_omitted_reason', result)

    def test_source_only_change_collapses_without_claiming_pass(self):
        spec = self.comparison(SVG.replace('<title>Example</title>', '<title id="brand">Example</title>'))
        result = build(spec, self.base, self.base / 'preview.png')
        self.assertEqual(result['mode'], 'preview')
        self.assertNotIn('verdict', result)

    def test_visible_change_keeps_comparison(self):
        proposed = SVG.replace('#3d434c', '#18b872') + '\n'
        result = build(self.comparison(proposed), self.base, self.base / 'comparison.png')
        self.assertEqual(result['mode'], 'comparison')
        self.assertTrue(all(panel['rendered'] for panel in result['panels'].values()))
        self.assertEqual(result['panels']['before']['size_bytes'], len(SVG.encode('utf-8')))
        self.assertEqual(result['panels']['after']['size_bytes'], len(proposed.encode('utf-8')))

    def test_dimension_change_keeps_comparison(self):
        result = build(self.comparison(SVG.replace('width="38" height="24"', 'width="76" height="48"')), self.base, self.base / 'comparison.png')
        self.assertEqual(result['mode'], 'comparison')

    def test_unavailable_source_stays_explicit_and_cli_returns_two(self):
        self.source.write_text(SVG.replace('<title>Example</title>', '<image href="https://example.invalid/test.png"/>'))
        spec = {'mode': 'preview', 'title': 'Example', 'subtitle': 'Rendering unavailable.',
                'icon': {'svg': 'submitted.svg'}, 'footer': 'See report for missing evidence.'}
        (self.base / 'visual.json').write_text(json.dumps(spec))
        result = subprocess.run([sys.executable, str(Path(__file__).with_name('render_comparison.py')),
                                 '--spec', str(self.base / 'visual.json'), '--output', str(self.base / 'preview.png')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        evidence = json.loads(result.stdout)
        self.assertFalse(evidence['panels']['icon']['rendered'])
        self.assertIn('nonlocal', evidence['panels']['icon']['reason'])
        self.assertEqual(evidence['panels']['icon']['size_bytes'], self.source.stat().st_size)
        self.assertTrue((self.base / 'preview.png').exists())

    def png_svg(self, payload=None, attribute='href'):
        if payload is None:
            buffer = io.BytesIO()
            Image.new('RGB', (38, 24), (24, 184, 114)).save(buffer, format='PNG')
            payload = base64.b64encode(buffer.getvalue()).decode()
        image = f'<image width="38" height="24" {attribute}="data:image/png;base64,{payload}"/>'
        svg = SVG.replace('<path fill="#3d434c" d="M1 1H37V23H1Z"/>', image)
        if attribute.startswith('xlink:'):
            svg = svg.replace('<svg ', '<svg xmlns:xlink="http://www.w3.org/1999/xlink" ', 1)
        return svg

    def test_embedded_png_renders_through_full_preview(self):
        for attribute in ('href', 'xlink:href'):
            with self.subTest(attribute=attribute):
                self.source.write_text(self.png_svg(attribute=attribute))
                spec = {'mode': 'preview', 'title': 'Example', 'subtitle': 'Embedded PNG.',
                        'icon': {'svg': 'submitted.svg'}, 'footer': 'See report.'}
                (self.base / 'visual.json').write_text(json.dumps(spec))
                result = subprocess.run([sys.executable, str(Path(__file__).with_name('render_comparison.py')),
                                         '--spec', str(self.base / 'visual.json'), '--output', str(self.base / 'preview.png')],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                evidence = json.loads(result.stdout)
                self.assertTrue(evidence['panels']['icon']['rendered'])
                with Image.open(self.base / 'preview.png') as image:
                    colors = {color for _, color in image.convert('RGB').getcolors(maxcolors=1 << 22)}
                    self.assertIn((24, 184, 114), colors)

    def test_invalid_embedded_data_is_still_rejected(self):
        for svg in (self.png_svg(payload='not*base64'), self.png_svg(payload=base64.b64encode(b'GIF89a').decode()),
                    SVG.replace('<title>Example</title>', '<image href="data:image/svg+xml;base64,PHN2Zy8+"/>'),
                    SVG.replace('<title>Example</title>', '<use href="data:image/png;base64,AAAA"/>')):
            with self.subTest(svg=svg[-80:]):
                with self.assertRaisesRegex(ValueError, 'nonlocal|embedded'):
                    inspect_source(self.source, svg.encode())

    def test_output_cannot_replace_source(self):
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            build(self.comparison(SVG), self.base, self.source)
        self.assertEqual(self.source.read_text(), SVG)


if __name__ == '__main__':
    unittest.main()
