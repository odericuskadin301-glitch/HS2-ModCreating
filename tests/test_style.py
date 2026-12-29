"""字体大小设置的纯逻辑测试（无需 QApplication）。"""

from __future__ import annotations

import unittest

import style


class FontSizeTests(unittest.TestCase):
    def test_defaults_match_parts(self) -> None:
        self.assertEqual(set(style.DEFAULT_FONT_SIZES), set(style.FONT_PARTS))
        for key, (_label, default, low, high) in style.FONT_PARTS.items():
            self.assertEqual(style.DEFAULT_FONT_SIZES[key], default)
            self.assertLessEqual(low, default)
            self.assertLessEqual(default, high)

    def test_normalize_clamps_and_filters(self) -> None:
        sizes = style.normalize_font_sizes(
            {"base": 999, "hero": 1, "hint": "abc", "unknown": 40}
        )
        self.assertEqual(set(sizes), set(style.FONT_PARTS))
        self.assertEqual(sizes["base"], style.FONT_PARTS["base"][3])
        self.assertEqual(sizes["hero"], style.FONT_PARTS["hero"][2])
        self.assertEqual(sizes["hint"], style.FONT_PARTS["hint"][1])
        self.assertNotIn("unknown", sizes)

    def test_normalize_none_returns_defaults(self) -> None:
        self.assertEqual(style.normalize_font_sizes(None), style.DEFAULT_FONT_SIZES)
        self.assertEqual(style.normalize_font_sizes({}), style.DEFAULT_FONT_SIZES)

    def test_build_style_sheet_contains_all_part_rules(self) -> None:
        custom = dict(style.DEFAULT_FONT_SIZES, base=14, log=11)
        sheet = style.build_style_sheet(custom)
        self.assertIn("font-size: 14px", sheet)
        self.assertIn("font-size: 11px", sheet)
        for selector in ("heroTitle", "pageTitle", "cardIcon", "cardTitle", "hintText", "logView", "previewLabel"):
            self.assertIn(selector, sheet)
        self.assertIn(style.STYLE_SHEET, sheet)


if __name__ == "__main__":
    unittest.main()
