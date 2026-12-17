from io import BytesIO
from pathlib import Path
import tempfile
import unittest

from dvd_remux.analysis import RecoveryError
from dvd_remux.sectors import ZERO
from .test_folders import pack


class Donors(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_donor_order_and_eligibility(self):
        from dvd_remux.rebuild import compare, select_sector
        from itertools import permutations
        base, a, b = (self.root/f"{n}.VOB" for n in range(3))
        pristine = [pack(i) for i in range(48)]
        damaged = pristine.copy()
        damaged[23] = ZERO
        base.write_bytes(b"".join(damaged))
        for p in (a, b):
            p.write_bytes(b"".join(pristine))
        for order in permutations([a, b]):
            out = BytesIO()
            result = compare([base, *order], out)
            self.assertEqual(result["repaired_sectors"], 1)
            self.assertEqual(out.getvalue(), a.read_bytes())
        b.write_bytes(pack(23)*48)
        for order in permutations([a,b]):
            with self.assertRaises(RecoveryError):
                compare([base,*order])
        self.assertEqual(select_sector([ZERO, pack(1), pack(2)])[0], ZERO)
        self.assertEqual(select_sector([ZERO, pack(1), b"bad"])[0], ZERO)
