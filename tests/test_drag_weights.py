"""Pure geometry regressions. Max-specific checks run in a disposable host."""
import math
import random
import unittest

from drag_weights.solver import Projection, basis, blend, dot, sub
from drag_weights.weights import average, hit_axis


class EnvelopeControlsTests(unittest.TestCase):
    def test_average_retains_zero_slots_without_spreading_unused_bones(self):
        source = {1: {1: .5, 2: .5, 3: 0.}, 2: {1: 1., 4: 0.}}
        result = average(source, set(), 3)
        self.assertEqual(result[1], {1: .75, 2: .25, 3: 0.})
        self.assertEqual(result[2], {1: .75, 2: .25, 4: 0.})

    def test_mean_uses_zero_for_absent_bones_and_preserves_source(self):
        source = {4: {1: .2, 2: .8}, 5: {2: .4, 7: .6}}
        result = average(source, set(), 3)
        self.assertEqual(set(result), {4, 5})
        for row in result.values():
            self.assertAlmostEqual(row[1], .1)
            self.assertAlmostEqual(row[2], .6)
            self.assertAlmostEqual(row[7], .3)
        self.assertNotIn(7, source[4])
        self.assertIsNot(result[4], result[5])

    def test_locked_mass_is_kept_per_vertex(self):
        result = average({4: {2: .6, 3: .4}, 5: {2: .2, 1: .8}}, {2}, 3)
        self.assertEqual(result[4][2], .6)
        self.assertEqual(result[5][2], .2)
        for row in result.values():
            self.assertAlmostEqual(sum(row.values()), 1)
            self.assertAlmostEqual(row[1], 2 * row[3])

    def test_average_rejects_partial_or_lossy_edits(self):
        with self.assertRaises(ValueError):
            average({1: {3: 1}}, set(), 2)
        with self.assertRaises(ValueError):
            average({1: {2: 1}, 3: {1: 1}}, set(), 1)
        with self.assertRaises(ValueError):
            average({1: {2: 1}, 3: {1: 1}}, {1, 2}, 3)

    def test_screen_center_axes_and_free_selection(self):
        tips = [(180, 100), (100, 20), (100, 100)]
        def hit(x, y):
            return hit_axis((x, y), (100, 100), tips)
        self.assertEqual(hit(102, 101), 'screen')
        self.assertEqual(hit(170, 102), 0)
        self.assertEqual(hit(99, 45), 1)
        self.assertIsNone(hit(150, 150))
        self.assertIsNone(hit(60, 100))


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
