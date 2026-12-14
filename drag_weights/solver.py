"""Project a world-space move onto the convex hull of unit Skin poses."""
import math


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, scale):
    return (a[0] * scale, a[1] * scale, a[2] * scale)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def unit(v):
    return mul(v, 1 / math.sqrt(dot(v, v)))


def basis(origin, bone, fallback=None):
    x = sub(bone, origin)
    if dot(x, x) < 1e-18:
        if fallback:
            return fallback
        raise ValueError('骨骼轴心与控制点重合，请换一根方向骨骼。')
    x = unit(x)
    up = (0, 0, 1) if abs(x[2]) < .999 else (0, 1, 0)
    y = unit(cross(up, x))
    return (x, y, cross(x, y))


def blend(points, weights):
    x = y = z = 0.0
    for p, w in zip(points, weights):
        x += p[0] * w
        y += p[1] * w
        z += p[2] * w
    return x, y, z


def _inverse_rows(vectors, ridge):
    # Cholesky of D D^T + ridge I. Its size stays 3x3 even with many bones.
    x, y, z = zip(*vectors)
    a = math.sqrt(sum(v*v for v in x) + ridge)
    b = sum(i*j for i, j in zip(x, y)) / a
    c = sum(i*j for i, j in zip(x, z)) / a
    d = math.sqrt(sum(v*v for v in y) + ridge - b*b)
    e = (sum(i*j for i, j in zip(y, z)) - b*c) / d
    f = math.sqrt(sum(v*v for v in z) + ridge - c*c - e*e)
    for vx, vy, vz in vectors:
        i = vx / a
        j = (vy - b*i) / d
        k = (vz - c*i - e*j) / f
        r = k / f
        q = (j - e*r) / d
        yield ((i - q*b - r*c) / a, q, r)


class Projection:
    """Active-set simplex least squares, biased toward the start of the stroke.

    The tiny scale-relative ridge resolves extra bones and coincident poses.
    Cache the affine map on each visited face, including rank-deficient faces.
    """
    def __init__(self, points):
        self.points = tuple(points)
        self.indices = tuple(range(len(points)))
        self.faces = {}
        self.axis = sub(points[-1], points[0])
        self.scale2 = max(math.dist(p, points[0]) ** 2 for p in points)
        self.ridge = self.scale2 * 1e-8

    def face(self, free):
        if free not in self.faces:
            center = blend((self.points[i] for i in free), [1 / len(free)] * len(free))
            vectors = [sub(self.points[i], center) for i in free]
            if len(self.faces) >= 32:
                self.faces.clear()
            rows = tuple(_inverse_rows(vectors, self.ridge))
            # Remove roundoff along the null space of a nearly flat hull.
            mean = blend(rows, [1 / len(rows)] * len(rows))
            self.faces[free] = tuple(sub(row, mean) for row in rows)
        return self.faces[free]

    def solve(self, target, prior):
        if not all(math.isfinite(v) for v in target):
            raise ValueError('移动目标无效。')
        if self.scale2 <= 1e-20:
            return prior
        if len(prior) == 2:
            t = dot(sub(target, self.points[0]), self.axis) / self.scale2
            t = min(1., max(0., t))
            return (1. - t, t)
        free = self.indices
        current = list(prior)
        for _ in range(6 * len(prior) + 10):
            offset = (1 - sum(prior[i] for i in free)) / len(free)
            base = [prior[i] + offset for i in free]
            delta = sub(target, blend((self.points[i] for i in free), base))
            trial = [0.] * len(prior)
            for i, value, row in zip(free, base, self.face(free)):
                trial[i] = value + dot(row, delta)
            # Walk to the first boundary. A clipped bone can re-enter below.
            negative = [i for i in free if trial[i] < -1e-9]
            if negative:
                step, hit = min((current[i] / (current[i] - trial[i]), i) for i in negative)
                current = [max(0., a + step * (b - a)) for a, b in zip(current, trial)]
                current[hit] = 0.
                free = tuple(i for i in free if i != hit)
                continue
            total = sum(max(0., w) for w in trial)
            current = [max(0., w) / total for w in trial]
            if len(free) == len(prior):
                return tuple(current)
            residual = sub(blend(self.points, current), target)
            ref = free[0]
            slopes = [(dot(sub(p, self.points[ref]), residual)
                       + self.ridge * (prior[ref] - current[ref] - prior[i]), i)
                      for i, p in enumerate(self.points) if i not in free]
            slope, enter = min(slopes)
            if slope >= -self.scale2 * 1e-11:
                return tuple(current)
            free = tuple(sorted((*free, enter)))
        raise ValueError('当前骨骼组合求解未收敛，已保留原权重。')
