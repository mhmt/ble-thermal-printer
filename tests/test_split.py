"""Split labels: two half-size labels on one, same or different content."""
import unittest

from PIL import ImageChops

from ble_thermal_printer import render, schema

W, H = 50, 16  # 384 x 128 dots (the print head is 48 mm wide)


def halves(img, across=True):
    w, h = img.size
    if across:
        return img.crop((0, 0, w // 2, h)), img.crop((w // 2, 0, w, h))
    return img.crop((0, 0, w, h // 2)), img.crop((0, h // 2, w, h))


def same(a, b) -> bool:
    return ImageChops.difference(a.convert("L"), b.convert("L")).getbbox() is None


def black(img) -> int:
    return img.convert("L").histogram()[0]


class Split(unittest.TestCase):
    def test_same_text_on_both_halves(self):
        img, label = render.compose("text", width_mm=W, height_mm=H, text="NAS-01", split="left_right",
                                    split_line=False)
        self.assertEqual(img.size, label.size_px)
        left, right = halves(img)
        self.assertTrue(same(left, right))
        self.assertGreater(black(left), 0)

    def test_flip2_turns_second_half(self):
        img, _ = render.compose("text", width_mm=W, height_mm=H, text="AB", split="left_right",
                                flip2=True, split_line=False)
        left, right = halves(img)
        self.assertTrue(same(left.rotate(180), right))
        self.assertFalse(same(left, right))

    def test_different_texts_share_font_size(self):
        img, _ = render.compose("text", width_mm=W, height_mm=H, text="A", text2="Longer text",
                                split="left_right", split_line=False)
        left, right = halves(img)
        self.assertFalse(same(left, right))
        # "A" alone would fill the half; with a shared size it stays as tall as the other half's letters
        a_alone, _ = render.compose("text", width_mm=W, height_mm=H, text="A", split="left_right",
                                    split_line=False)
        self.assertLess(black(left), black(halves(a_alone)[0]))

    def test_fixed_font_size_is_kept(self):
        a, _ = render.compose("text", width_mm=W, height_mm=H, text="A", text2="B", font_size=40,
                              split="left_right", split_line=False)
        b, _ = render.compose("text", width_mm=W, height_mm=H, text="A", font_size=40,
                              split="left_right", split_line=False)
        self.assertTrue(same(halves(a)[0], halves(b)[0]))

    def test_empty_second_text_leaves_half_blank(self):
        img, _ = render.compose("text", width_mm=W, height_mm=H, text="A", text2="",
                                split="left_right", split_line=False)
        self.assertEqual(black(halves(img)[1]), 0)

    def test_top_bottom_and_line(self):
        img, _ = render.compose("text", width_mm=40, height_mm=30, text="X", split="top_bottom")
        w, h = img.size
        line = img.convert("L").crop((0, h // 2 - 1, w, h // 2 + 1))
        self.assertGreater(black(line), 0)
        no_line, _ = render.compose("text", width_mm=40, height_mm=30, text="X", split="top_bottom",
                                    split_line=False)
        self.assertEqual(black(no_line.convert("L").crop((0, h // 2 - 1, w, h // 2 + 1))), 0)

    def test_gap_is_blank(self):
        img, _ = render.compose("text", width_mm=W, height_mm=H, text="WWWWWW", margin_mm=0,
                                split="left_right", split_gap_mm=6, split_line=False)
        w, h = img.size
        self.assertEqual(black(img.crop((w // 2 - 20, 0, w // 2 + 20, h))), 0)

    def test_other_kinds_repeat(self):
        img, _ = render.compose("qr", width_mm=W, height_mm=H, data="https://example.com",
                                split="left_right", split_line=False)
        left, right = halves(img)
        self.assertTrue(same(left, right))

    def test_with_trim(self):
        img, label = render.compose("text", width_mm=W, height_mm=H, text="A", split="left_right",
                                    trim_top_mm=1, trim_bottom_mm=1)
        self.assertEqual(img.size, label.size_px)

    def test_too_small(self):
        with self.assertRaises(render.RenderError) as cm:
            render.compose("text", width_mm=W, height_mm=H, text="A", split="left_right", split_gap_mm=45)
        self.assertEqual(cm.exception.code, "split_too_small")


class SplitSchema(unittest.TestCase):
    def test_defaults(self):
        kw = schema.label_request({"kind": "text", "text": "a", "width_mm": W, "height_mm": H}).compose_kwargs
        self.assertEqual(kw["split"], "none")
        self.assertNotIn("text2", kw)

    def test_split_fields(self):
        kw = schema.label_request({"kind": "text", "text": "a", "text2": "b", "split": "left_right",
                                   "split_gap_mm": 4, "flip2": True, "split_line": False,
                                   "width_mm": W, "height_mm": H}).compose_kwargs
        self.assertEqual((kw["split"], kw["text2"], kw["split_gap_mm"], kw["flip2"], kw["split_line"]),
                         ("left_right", "b", 4.0, True, False))
        render.compose("text", width_mm=W, height_mm=H, **kw)

    def test_text2_null_means_same(self):
        kw = schema.label_request({"kind": "text", "text": "a", "text2": None, "split": "top_bottom",
                                   "width_mm": W, "height_mm": H}).compose_kwargs
        self.assertNotIn("text2", kw)

    def test_text2_ignored_without_split_or_for_other_kinds(self):
        kw = schema.label_request({"kind": "text", "text": "a", "text2": "b", "width_mm": W,
                                   "height_mm": H}).compose_kwargs
        self.assertNotIn("text2", kw)
        kw = schema.label_request({"kind": "qr", "data": "x", "text2": "b", "split": "left_right",
                                   "width_mm": W, "height_mm": H}).compose_kwargs
        self.assertNotIn("text2", kw)

    def test_invalid(self):
        for bad in ({"split": "diagonal"}, {"split": "left_right", "split_gap_mm": 50},
                    {"split": "left_right", "flip2": "yes"}):
            with self.assertRaises(schema.ValidationError):
                schema.label_request({"kind": "text", "text": "a", "width_mm": W, "height_mm": H, **bad})


if __name__ == "__main__":
    unittest.main()
