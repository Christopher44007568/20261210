import unittest

from stochround.kernels import sr_commit_python
from stochround.native import load_native
from stochround.updater import SRUpdater
from stochround.workload import synthetic_gradients


@unittest.skipIf(load_native() is None, "native kernel library not built")
class TestNativeParity(unittest.TestCase):
    def test_native_matches_python_bitwise(self):
        n, steps = 96, 5
        p0 = [0.25 * ((i * 37) % 19 - 9) for i in range(n)]
        for m in (10, 16, 23):
            py = SRUpdater(p0, seed=20261210, lr=0.03, beta=0.9,
                           mantissa_bits=m, kernel="python")
            nat = SRUpdater(p0, seed=20261210, lr=0.03, beta=0.9,
                            mantissa_bits=m, kernel="native")
            self.assertTrue(nat.uses_native())
            for t in range(steps):
                grad = synthetic_gradients(20261210, t, n, scale=0.15)
                py.commit(grad)
                nat.commit(grad)
            self.assertEqual(py.p, nat.p, msg=f"params differ at m={m}")
            self.assertEqual(py.mom, nat.mom, msg=f"momentum differ at m={m}")

    def test_native_kernel_direct_call(self):
        lib = load_native()
        self.assertIsNotNone(lib)
        up = SRUpdater([1.0, -2.0, 3.0], seed=1, mantissa_bits=16,
                       kernel="native")
        up.commit([0.1, -0.2, 0.3])
        self.assertEqual(len(up.p), 3)
        self.assertEqual(up.on_grid_violations(), 0)


if __name__ == "__main__":
    unittest.main()
