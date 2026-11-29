"""Tests for the ``python -m compressor`` command line interface."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from compressor.cli import main


class CliTests(unittest.TestCase):
    def test_methods_command(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(["methods"])
        self.assertEqual(code, 0)
        self.assertIn("Codecs génériques sans perte", output.getvalue())
        self.assertIn("Codecs image", output.getvalue())

    def test_compress_empty_file_then_restore_and_inspect(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "empty.bin"
            source.write_bytes(b"")
            output_dir = root / "out"

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = main(["compress", str(source), "--output", str(output_dir)])
            self.assertEqual(code, 0)
            self.assertIn("Sélection", stdout.getvalue())

            container = output_dir / "empty.bin.bin"
            self.assertTrue(container.is_file())

            inspect_output = io.StringIO()
            with contextlib.redirect_stdout(inspect_output):
                code = main(["inspect", str(container)])
            self.assertEqual(code, 0)
            self.assertIn("Version du conteneur : 2", inspect_output.getvalue())

            restored_dir = root / "restored"
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["restore", str(container), "--output", str(restored_dir)])
            self.assertEqual(code, 0)
            self.assertEqual((restored_dir / "empty.bin").read_bytes(), b"")

    def test_invalid_quality_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "file.bin"
            source.write_bytes(b"data")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = main(
                    ["compress", str(source), "--quality", "not-a-number"]
                )
            self.assertEqual(code, 2)
            self.assertIn("--quality", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
