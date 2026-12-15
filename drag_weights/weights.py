"""Selection-wide edits, independent of the host's modifier stack."""


def average(rows, locked, limit):
    """Share the mean of each bone, retaining each vertex's own locked mass."""
    if len(rows) < 2:
        raise ValueError('请至少选择两个顶点再平均权重。')
    totals = {}
    for row in rows.values():
        for k, value in row.items():
            if k not in locked and value > 0:
                totals[k] = totals.get(k, 0.) + value
    total = sum(totals.values())
    if not total:
        raise ValueError('选区的所有影响都已锁定。')
    result = {}
    for i, row in rows.items():
        fixed = {k: v for k, v in row.items() if k in locked or v == 0.}
        free = 1. - sum(fixed.values())
        if free > 1e-7:
            fixed.update((k, weight * free / total) for k, weight in totals.items())
        if len(fixed) > limit:
            raise ValueError(f'平均后顶点 {i} 的影响数将超过 Skin 上限 {limit}，没有修改。')
        result[i] = fixed
    return result


def hit_axis(xy, origin, tips, scale=1.):
    """Keep the center free of axis hits. Ctrl, Alt and Shift bypass the gizmo."""
    x, y = xy[0] - origin[0], xy[1] - origin[1]
    if x*x + y*y <= (7*scale)**2:
        return 'screen'
    nearest = (7*scale)**2
    result = None
    for i, tip in enumerate(tips):
        dx, dy = tip[0] - origin[0], tip[1] - origin[1]
        length2 = dx*dx + dy*dy
        if length2 < (14*scale)**2:
            continue
        t = (x*dx + y*dy) / length2
        if not .13 < t < 1.12:
            continue
        distance = (x-t*dx)**2+(y-t*dy)**2
        if distance < nearest:
            result, nearest = i, distance
    return result
