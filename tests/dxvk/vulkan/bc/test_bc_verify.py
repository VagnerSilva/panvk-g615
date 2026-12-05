import math
import struct
import tempfile
import unittest
from pathlib import Path

import bc_verify


class BCVerifyTests(unittest.TestCase):
    def test_compare_rejects_incomplete_or_invalid_texels(self):
        ref = [[0.0, 0.0, 0.0, 1.0], [1.0, 0.0, 0.0, 1.0]]
        cases = [
            ([], ref),
            (ref[:1], ref),
            (ref + ref[:1], ref),
            ([], []),
            ([[0.0, 0.0, 0.0]], ref[:1]),
            (ref[:1], [[0.0, 0.0, 0.0]]),
        ]
        for dev, expected in cases:
            with self.subTest(dev=dev, expected=expected):
                with self.assertRaises(ValueError):
                    bc_verify.compare("BC3_UNORM", dev, expected)
        for value in (math.nan, math.inf, -math.inf):
            for srgb in (False, True):
                name = "BC3_SRGB" if srgb else "BC3_UNORM"
                with self.subTest(value=value, name=name):
                    bad = [[value, 0.0, 0.0, 1.0]]
                    with self.assertRaises(ValueError):
                        bc_verify.compare(name, bad, ref[:1])
                    with self.assertRaises(ValueError):
                        bc_verify.compare(name, ref[:1], bad)

    def test_load_f4_requires_the_complete_readback(self):
        texels = bc_verify.LAYERS * sum(w * h for w, h, _, _ in bc_verify.MIPS)
        pixel = struct.pack("4f", 0.0, 0.0, 0.0, 1.0)
        complete = pixel * texels
        with tempfile.TemporaryDirectory(prefix="panvk-bc-readback-") as temp:
            path = Path(temp) / "BC3_UNORM.up"
            for raw in (b"", complete[:-16], complete[:-1], complete + pixel):
                path.write_bytes(raw)
                with self.subTest(size=len(raw)):
                    with self.assertRaises(ValueError):
                        bc_verify.load_f4(path)
            path.write_bytes(complete)
            self.assertEqual(bc_verify.load_f4(path), [[0.0, 0.0, 0.0, 1.0]] * texels)

    def test_valid_comparisons_preserve_error_and_srgb_semantics(self):
        ref = [[0.0, 0.0, 0.0, 1.0]]
        dev = [[1.0 / 255, 0.0, 0.0, 1.0]]
        worst, mse = bc_verify.compare("BC3_UNORM", dev, ref)
        self.assertAlmostEqual(worst, 1.0)
        self.assertAlmostEqual(mse, 0.25)
        encoded = 0.5
        linear = ((encoded + 0.055) / 1.055) ** 2.4
        worst, mse = bc_verify.compare(
            "BC3_SRGB", [[linear, linear, linear, 0.5]],
            [[encoded, encoded, encoded, 0.5]],
        )
        self.assertAlmostEqual(worst, 0.0)
        self.assertAlmostEqual(mse, 0.0)
        worst, mse = bc_verify.compare(
            "BC3_SRGB", [[linear, linear, linear, 0.5 - 1.0 / 255]],
            [[encoded, encoded, encoded, 0.5]],
        )
        self.assertAlmostEqual(worst, 1.0)
        self.assertAlmostEqual(mse, 0.25)


if __name__ == "__main__":
    unittest.main()
