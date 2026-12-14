"""Pure geometry regressions. Max-specific checks run in a disposable host."""
import math
import random
import unittest

from drag_weights.solver import Projection, basis, blend, dot, sub


class MappingTests(unittest.TestCase):
    def test_independent_limits_and_off_axis_snap(self):
        line = Projection([(1, 2, 3), (11, 2, 3)])
        for prior, expected in ((.8, 1.), (.25, .65)):
            w = line.solve((1 + 10 * prior + 4, 88, -45), (1-prior, prior))
            self.assertAlmostEqual(w[1], expected)
            self.assertEqual(blend(line.points, w)[1:], (2., 3.))

    def test_tetrahedron_inside_and_outside(self):
        tet = Projection([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
        for target, expected in [((.2, .3, .4), (.1, .2, .3, .4)),
                                 ((2, 2, 2), (0, 1/3, 1/3, 1/3)),
                                 ((-1, -2, -3), (1, 0, 0, 0))]:
            self.assertLess(math.dist(tet.solve(target, (.25,) * 4), expected), 1e-6)

    def test_underdetermined_and_degenerate_poses(self):
        point = (2, 3, 4)
        prior = (.15, .25, .6)
        self.assertEqual(Projection([point]*3).solve((300, 4, 9), prior), prior)
        mapping = Projection([(1, 0, 0), (1, 0, 0), (0, 0, 0)])
        self.assertLess(math.dist(mapping.solve((.6, 0, 0), prior), (.25, .35, .4)), 1e-7)
        self.assertLess(math.dist(mapping.solve((.4, 0, 0), prior), prior), 1e-7)

    def test_closest_point_on_random_hulls(self):
        rng = random.Random(15)
        for n in (3, 4, 5, 8):
            for _ in range(40):
                poses = [tuple(rng.random() for _ in range(3)) for j in range(n)]
                prior = [1/n]*n
                target = tuple(rng.uniform(-1., 2.) for _ in range(3))
                result = Projection(poses).solve(target, prior)
                self.assertAlmostEqual(sum(result), 1)
                self.assertGreaterEqual(min(result), 0)
                p = blend(poses, result)
                # No feasible direction may shorten the residual.
                self.assertLess(max(dot(sub(target, p), sub(q, p)) for q in poses), 1e-5)

    def test_bone_coordinates(self):
        for b in ((1, 3, 2), (0, 0, 7), (0, 0, -3)):
            frame = basis((0, 0, 0), b)
            self.assertAlmostEqual(dot(frame[0], b), math.dist((0, 0, 0), b))
            for a in frame:
                self.assertAlmostEqual(dot(a, a), 1)
            self.assertAlmostEqual(dot(frame[0], frame[1]), 0)
        with self.assertRaises(ValueError):
            basis((0, 0, 0), (0, 0, 0))
