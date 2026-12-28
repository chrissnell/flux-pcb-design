"""Run with: python3 -m unittest discover tests"""
import json
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import impedance as imp  # noqa: E402

with open(os.path.join(ROOT, "tests", "fixtures", "jlc_reference.json")) as f:
    REF = json.load(f)


class AgainstJLC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = imp.load()

    def test_solver(self):
        for r in REF["solver"]:
            with self.subTest(r["type"], **r["args"]):
                z, er = imp.impedance(**r["args"])
                self.assertLess(abs(z / r["z"] - 1), 0.0075)
                self.assertLess(abs(er / r["er_eff"] - 1), 0.0125)

    def test_layer_geometry(self):
        for name, layer, up, down, h1, h2, t1, w2 in REF["derive"]:
            with self.subTest(name, layer=layer, up=up, down=down):
                d = imp.derive(self.db, imp.find_stackup(self.db, name), layer, up, down)
                self.assertAlmostEqual(d["H1"], h1, delta=0.005)
                if h2 is not None:
                    self.assertAlmostEqual(d["H2"], h2, delta=0.005)
                self.assertEqual(d["T1"], t1)
                self.assertAlmostEqual(8 - d["etch"], w2)

    def test_widths_from_stackup_name(self):
        for name, width, ohms in REF["widths_50ohm_L1"]:
            with self.subTest(name):
                d = imp.derive(self.db, imp.find_stackup(self.db, name), 1)
                z, _ = imp.impedance(**imp.geometry(d, width))
                self.assertLess(abs(z / ohms - 1), 0.005)


class Behaviour(unittest.TestCase):
    def test_width_round_trip(self):
        db = imp.load()
        d = imp.derive(db, imp.find_stackup(db, "JLC04161H-7628"), 1)
        for target, kw in ((50, {}), (90, {"spacing": 6}), (50, {"gap": 8}), (100, {"spacing": 6, "gap": 8})):
            with self.subTest(target, **kw):
                w = imp.solve_width(target, lambda w: imp.geometry(d, w, **kw))
                self.assertAlmostEqual(imp.impedance(**imp.geometry(d, w, **kw))[0], target, delta=0.02)

    def test_unreachable_target(self):
        db = imp.load()
        d = imp.derive(db, imp.find_stackup(db, "JLC04161H-1080"), 1)
        self.assertIsNone(imp.solve_width(200, lambda w: imp.geometry(d, w)))

    def test_rejects_bad_geometry(self):
        with self.assertRaises(ValueError):
            imp.impedance(H1=8, W1=5, W2=-1, T1=1.6, Er1=4.3)


if __name__ == "__main__":
    unittest.main()
