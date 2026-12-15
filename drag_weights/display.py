"""Shared weight ramp and viewport geometry. Bone highlights are overlays."""
from pymxs import runtime as rt

STOPS = ((80, 157, 255), (39, 203, 189), (145, 215, 60), (255, 192, 43), (255, 99, 67))


def color(weight):
    value = min(1., max(0., weight)) * (len(STOPS) - 1)
    index = min(len(STOPS) - 2, int(value))
    return tuple(round(a + (b-a) * (value-index)) for a, b in zip(STOPS[index], STOPS[index+1]))


def box(node):
    tm = node.transform
    lo, hi = rt.nodeGetBoundingBox(node, tm)
    return rt.Array(*(rt.Point3(x, y, z) * tm for z in (lo.z, hi.z)
                      for x, y in ((lo.x, lo.y), (hi.x, lo.y), (hi.x, hi.y), (lo.x, hi.y))))


class Display:
    def __init__(self, session):
        self.keys = sorted({k for v in session.vertices.values() for k in v.endpoints} |
                           {k for row in session.current.values() for k in row})
        self.outlines = {k: box(session.bones[k]) for k in self.keys}

    def draw(self, session, lines, highlight, labels, markers):
        totals = dict.fromkeys(self.keys, 0.)
        for row in session.current.values():
            for k, w in row.items():
                totals[k] += w
        rays, bones, free, limited = [], [], [], []
        single = len(session.ids) == 1
        for key, total in totals.items():
            weight = total / len(session.ids)
            bone = session.bones[key]
            if highlight and total > 0:
                bones.append(rt.Array(self.outlines[key], rt.Color(170, 241, 69),
                                      bone.transform.row4, '  ' + str(bone.name) if labels else ''))
            if lines and single and session.vertices:
                vertex = session.vertices[session.ids[0]]
                text = f'   {bone.name}  {weight:.1%}' if labels else ''
                rays.append(rt.Array(rt.Point3(*session.points[0]), rt.Point3(*vertex.endpoints[key]),
                                     rt.Color(*color(weight)), text))
        if markers:
            for i, p in zip(session.ids, session.points):
                (limited if i in session.clamped else free).extend(p)
        rt.LXDragData = rt.Array(rt.Array(*rays), rt.Array(*bones), rt.LXDragMarkers(rt.Array(*free)),
                                 rt.LXDragMarkers(rt.Array(*limited)))
        rt.setNeedsRedraw()
        return totals
