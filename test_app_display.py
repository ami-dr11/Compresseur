"""Regression tests for the display of the compression result in app.py."""

from __future__ import annotations

import unittest
from io import BytesIO

from PIL import Image
from streamlit.testing.v1 import AppTest


def make_gradient() -> bytes:
    image = Image.new("RGB", (96, 96))
    pixels = image.load()
    for y in range(96):
        for x in range(96):
            pixels[x, y] = (x * 2, y * 2, (x + y))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class AppDisplayTests(unittest.TestCase):
    def test_result_tiles_show_short_method_and_measured_metrics(self):
        at = AppTest.from_file("app.py", default_timeout=180)
        at.run()
        at.file_uploader[0].set_value(
            ("gradient.png", make_gradient(), "image/png")
        )
        at.run()
        at.button[0].click()
        at.run()

        self.assertEqual([str(error.value) for error in at.exception], [])
        values = {metric.label: metric.value for metric in at.metric}
        self.assertLessEqual(len(values["Méthode utilisée"]), 20)
        self.assertNotEqual(values["MSE"], "N/A")
        self.assertNotEqual(values["PSNR"], "N/A")
        self.assertNotEqual(values["SSIM"], "N/A")
        self.assertTrue(
            any("Méthode détaillée" in caption.value for caption in at.caption)
        )
        self.assertEqual(len(at.get("download_button")), 2)
        self.assertTrue(any("Fichier natif" in c.value for c in at.caption))


if __name__ == "__main__":
    unittest.main()
