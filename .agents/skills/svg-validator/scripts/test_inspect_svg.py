#!/usr/bin/env python3
"""Regression cases for the source facts that match the repository's CI rules."""

import unittest

from inspect_svg import inspect_bytes


OUTER = 'M35 0H3C1.3 0 0 1.3 0 3v18c0 1.7 1.4 3 3 3h32c1.7 0 3-1.3 3-3V3c0-1.7-1.4-3-3-3z'
INNER = 'M35 1c1.1 0 2 .9 2 2v18c0 1.1-.9 2-2 2H3c-1.1 0-2-.9-2-2V3c0-1.1.9-2 2-2h32'
TEMPLATE = ('<svg xmlns="http://www.w3.org/2000/svg" role="img" viewBox="0 0 38 24" width="38" height="24" aria-labelledby="pi-newpay">'
            '<title id="pi-newpay">NewPay</title><path opacity=".07" d="' + OUTER + '"/><path fill="#fff" d="' + INNER + '"/></svg>')


def inspect(svg):
    return inspect_bytes(svg.encode())


class InspectTests(unittest.TestCase):
    def test_template_meets_ci_facts(self):
        result = inspect(TEMPLATE)
        self.assertTrue(result['dimensions_are_38_by_24'])
        self.assertTrue(result['viewbox_is_0_0_38_24'])
        self.assertTrue(result['title_is_first_child'])
        self.assertEqual(result['ids_without_pi_prefix'], [])
        self.assertEqual(result['border_element']['kind'], 'path')
        self.assertTrue(result['border_element']['opacity_is_07'])
        self.assertTrue(all(result['border_template_attributes'].values()))

    def test_rect_border_is_found_but_is_not_the_template(self):
        svg = TEMPLATE.replace('<path opacity=".07" d="' + OUTER + '"/>', '<rect stroke="#000" stroke-opacity=".07" width="38" height="24" rx="2"/>')
        result = inspect(svg)
        self.assertEqual(result['border_element']['kind'], 'rect')
        self.assertTrue(result['border_element']['black'])
        self.assertFalse(result['border_template_attributes']['first_is_outer_path'])

    def test_missing_border_is_reported(self):
        svg = TEMPLATE.replace('<path opacity=".07" d="' + OUTER + '"/>', '')
        self.assertIsNone(inspect(svg)['border_element'])

    def test_other_dimensions_and_viewbox_fail(self):
        result = inspect(TEMPLATE.replace('viewBox="0 0 38 24" width="38" height="24"', 'viewBox="0 0 76 48" width="76" height="48"'))
        self.assertFalse(result['dimensions_are_38_by_24'])
        self.assertFalse(result['viewbox_is_0_0_38_24'])

    def test_pixel_units_are_accepted(self):
        self.assertTrue(inspect(TEMPLATE.replace('width="38" height="24"', 'width="38px" height="24px"'))['dimensions_are_38_by_24'])

    def test_title_not_first_and_id_prefix(self):
        svg = TEMPLATE.replace('<title id="pi-newpay">NewPay</title>', '<g id="logo"/><title id="pi-newpay">NewPay</title>')
        result = inspect(svg)
        self.assertFalse(result['title_is_first_child'])
        self.assertEqual(result['ids_without_pi_prefix'], ['logo'])

    def test_size_limits_use_1024_byte_kilobytes(self):
        padding = '<desc>' + 'x' * (10 * 1024) + '</desc>'
        result = inspect(TEMPLATE.replace('</svg>', padding + '</svg>'))
        self.assertFalse(result['under_soft_limit'])
        self.assertTrue(result['under_hard_limit'])
        result = inspect(TEMPLATE.replace('</svg>', padding * 2 + '</svg>'))
        self.assertFalse(result['under_hard_limit'])

    def test_base64_png_image_is_identified(self):
        svg = TEMPLATE.replace('</svg>', '<image href="data:image/png;base64,iVBORw0KGgo=" width="10" height="10"/></svg>')
        self.assertEqual([image['base64_png'] for image in inspect(svg)['images']], [True])


if __name__ == '__main__':
    unittest.main()
