import unittest

from compression_core import CompressionError, compress_file, decompress_file


class CompressionCoreTests(unittest.TestCase):
    def test_round_trip_empty_and_binary_files(self):
        for data in (b"", bytes(range(256)) * 20):
            with self.subTest(size=len(data)):
                container, metadata = compress_file(data, "source.bin")
                restored, filename = decompress_file(container)
                self.assertEqual(restored, data)
                self.assertEqual(filename, "source.bin")
                self.assertEqual(metadata["original_size"], len(data))

    def test_rejects_unknown_container(self):
        with self.assertRaises(CompressionError):
            decompress_file(b"not a compression container")

    def test_detects_corrupted_payload(self):
        container, _ = compress_file(b"repeat me" * 100, "source.txt")
        corrupted = container[:-1] + bytes([container[-1] ^ 0xFF])
        with self.assertRaises(CompressionError):
            decompress_file(corrupted)


if __name__ == "__main__":
    unittest.main()
