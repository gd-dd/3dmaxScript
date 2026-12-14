"""Skin I/O and undo for the native move handle. Vertex and bone IDs are 1-based."""
from contextlib import contextmanager
import json
import math

import pymxs
from pymxs import runtime as rt

from .solver import Projection, add, blend, dot, mul, sub


def vec(p):
    return float(p.x), float(p.y), float(p.z)


def bones(skin):
    result = {}
    for index in range(1, rt.skinOps.getNumberBones(skin) + 1):
        node = rt.skinOps.getBoneNode(skin, index)
        if not node or not rt.isValidNode(node):
            raise ValueError('Skin 中有失效骨骼，请先修复骨骼列表。')
        result[index] = node
    return result


def locked_ids(obj, influences):
    raw = rt.getUserProp(obj, 'LXRigProfile')
    data = json.loads(str(raw)) if raw else {}
    saved = data.get('_boneNodes')
    if saved is None:
        return set(map(int, data.get('locked', [])))
    locked = {saved.get(str(i)) for i in data.get('locked', [])}
    return {i for i, b in influences.items() if str(rt.getHandleByAnim(b)) in locked}


def rows(skin, ids):
    data = rt.LXDragRows(skin, rt.Array(*ids))
    return {i: {int(pair[0]): float(pair[1]) for pair in row} for i, row in zip(ids, data)}


def positions(obj, ids, count):
    return [vec(p) for p in rt.LXDragPositions(obj, rt.Array(*ids), count)]


def different(a, b, tolerance=2e-5):
    return any(abs(a.get(k, 0.) - b.get(k, 0.)) > tolerance for k in a.keys() | b.keys())


def write(skin, changes, verify=False):
    if not changes:
        return
    batch = []
    for vertex, row in changes.items():
        if not row or abs(sum(row.values()) - 1) > 2e-5 or not all(0 <= v <= 1.00001 for v in row.values()):
            raise ValueError(f'顶点 {vertex} 的权重无法归一化。')
        batch.append(rt.Array(vertex, rt.Array(*row), rt.Array(*row.values())))
    rt.LXDragWrite(skin, rt.Array(*batch))
    if verify:
        rt.completeRedraw()
        actual = rows(skin, changes)
        for i, row in changes.items():
            if different(actual[i], row):
                raise RuntimeError(f'顶点 {i} 权重读回不一致，请检查 Skin 影响数、锁定与排除设置。')


@contextmanager
def transaction(title):
    # pymxs.undo swallows Python exceptions. Re-raise after Max cancels the hold.
    if rt.theHold.Holding():
        raise RuntimeError('请先完成当前 Max 操作。')
    error = None
    with pymxs.undo(True, title):
        try:
            yield
        except Exception as exc:
            error = exc
            raise
    if error is not None:
        raise error


class History:
    """SkinOps writes lack restore objects. Track sparse edits with a detached
    animatable float so native undo also works after the window has closed.
    """
    def __init__(self):
        self.track = rt.bezier_float()
        with pymxs.undo(False), pymxs.animate(False):
            self.track.value = 0.
        self.cursor = 0
        self.edits = []

    def record(self, session, before, after):
        with pymxs.animate(False):
            self.track.value = float(self.cursor + 1)
        identity = {k: int(rt.getHandleByAnim(v)) for k, v in session.bones.items()}
        self.edits[self.cursor:] = [(session.obj, session.skin, session.count, identity, before, after)]
        self.cursor += 1

    def restore(self):
        target = int(round(self.track.value))
        while target != self.cursor:
            redo = target > self.cursor
            index = self.cursor if redo else self.cursor - 1
            obj, skin, count, identity, before, after = self.edits[index]
            self.cursor += 1 if redo else -1
            if not rt.isValidNode(obj) or skin not in list(obj.modifiers):
                continue
            if rt.skinOps.getNumberVertices(skin) != count:
                continue
            current = {int(rt.getHandleByAnim(b)): k for k, b in bones(skin).items()}
            patch = after if redo else before
            if any(identity[k] not in current for row in patch.values() for k in row):
                continue
            remapped = {i: {current[identity[k]]: w for k, w in row.items()} for i, row in patch.items()}
            with pymxs.undo(False):
                write(skin, remapped, verify=True)
        rt.redrawViews()


def bind_samples(obj, influences, supports, weights, starts):
    """Fast path for an unmodified base mesh. Check it against evaluated Skin.

    Object offsets, special stretch controllers, or an upstream modifier can
    change the bind calculation. Use the host probe whenever it disagrees.
    """
    if len(obj.modifiers) != 1 or any(len(weights[i]) != len(keys) for i, keys in supports.items()):
        return None
    base = obj.baseObject
    kind = str(rt.classOf(base)).lower()
    if kind not in ('editable_mesh', 'editable_poly'):
        return None
    try:
        if kind == 'editable_poly':
            get = rt.polyOp.getVert
        else:
            base = base.mesh
            get = rt.getVert
        bind = rt.skinUtils.getMeshBindTM(obj)
        transforms = {}
        for k in {key for keys in supports.values() for key in keys}:
            bone = influences[k]
            transforms[k] = bind * rt.inverse(rt.skinUtils.getBoneBindTM(obj, bone)) * bone.objectTransform
        samples = {}
        for (i, keys), expected in zip(supports.items(), starts):
            p = get(base, i)
            poses = {k: vec(p * transforms[k]) for k in keys}
            row = weights[i]
            predicted = blend((poses[k] for k in row), row.values())
            if math.dist(predicted, expected) > max(1e-5, 5e-7 * math.dist(expected, (0, 0, 0))):
                return None
            samples[i] = poses
        return samples
    except (RuntimeError, AttributeError, TypeError):
        return None


def sample(obj, skin, ids, supports, count):
    # Each pass probes one influence per vertex on a private copy. Cost scales
    # with the widest row, not with the number of bones in the whole skeleton.
    samples = {i: {} for i in ids}
    index = list(obj.modifiers).index(skin)
    level = rt.subObjectLevel
    pinned = rt.modPanel.getPinStack()
    with pymxs.undo(False), pymxs.animate(False), pymxs.redraw(False):
        scratch = rt.copy(obj)
        try:
            other = scratch.modifiers[index]
            rt.subObjectLevel = 0
            if pinned:
                rt.modPanel.setPinStack(False)
            rt.select(scratch)
            rt.modPanel.setCurrentObject(other)
            positions(scratch, ids, count)
            if other == skin or bones(other) != bones(skin):
                raise ValueError('无法建立独立的 Skin 采样副本。')
            for j in range(max(len(s) for s in supports.values())):
                batch = {i: {keys[j]: 1.} for i, keys in supports.items() if j < len(keys)}
                write(other, batch)
                for i, p in zip(batch, positions(scratch, batch, count)):
                    samples[i][supports[i][j]] = p
        finally:
            rt.delete(scratch)
            rt.select(obj)
            rt.modPanel.setCurrentObject(skin)
            if pinned:
                rt.modPanel.setPinStack(True)
            if level:
                rt.subObjectLevel = level
            rt.skinOps.selectVertices(skin, rt.Array(*ids))
    return samples


class Vertex:
    def __init__(self, position, row, endpoints, locked):
        self.endpoints = endpoints
        self.keys = tuple(k for k in endpoints if k not in locked)
        self.fixed = {k: w for k, w in row.items() if k in locked}
        self.mass = 1 - sum(self.fixed.values())
        self.anchor = blend((endpoints[k] for k in self.fixed), self.fixed.values())
        self.projection = Projection([endpoints[k] for k in self.keys]) if self.keys else None
        self.start = position
        reconstructed = blend((endpoints[k] for k in row), row.values())
        if math.dist(reconstructed, position) > max(1e-4, 5e-6 * math.dist(position, (0, 0, 0))):
            raise ValueError('当前模型不符合线性蒙皮，请检查 Skin 上方修改器、双四元数与绑定。')

    def solve(self, row, delta):
        if len(self.keys) < 2 or self.mass < 1e-7 or dot(delta, delta) < 1e-20:
            return row, self.start
        target = mul(sub(add(self.start, delta), self.anchor), 1 / self.mass)
        prior = tuple(row.get(k, 0.) / self.mass for k in self.keys)
        weights = self.projection.solve(target, prior)
        result = dict(self.fixed)
        total = sum(w for w in weights if w > 1e-8)
        for key, w in zip(self.keys, weights):
            if w > 1e-8:
                result[key] = w * self.mass / total
        return result, blend((self.endpoints[k] for k in result), result.values())


class Session:
    def __init__(self, obj, skin, history):
        self.obj = obj
        self.skin = skin
        self.history = history
        self.count = int(rt.skinOps.getNumberVertices(skin))
        self.bones = bones(skin)
        self.locked = locked_ids(obj, self.bones)
        self.ids = ()
        self.vertices = {}
        self.before = {}
        self.current = {}
        self.active = False
        self.written = set()

    def check(self):
        if not rt.isValidNode(self.obj) or self.skin not in list(self.obj.modifiers):
            raise ValueError('模型或 Skin 已改变，请重新读取。')
        if rt.skinOps.getNumberVertices(self.skin) != self.count or bones(self.skin) != self.bones:
            raise ValueError('拓扑或骨骼列表已改变，请重新读取。')

    def prepare(self, ids, extra=()):
        self.check()
        self.ids = tuple(ids)
        self.before = rows(self.skin, self.ids)
        self.current = self.before
        self.vertices = {}
        if not ids:
            return
        for i, row in self.before.items():
            if (not row or abs(sum(row.values()) - 1) > 2e-5 or
                    rt.skinOps.isUnNormalizeVertex(self.skin, i) or rt.skinOps.isRigidVertex(self.skin, i)):
                raise ValueError(f'顶点 {i} 需要归一化、非刚性 Skin 权重。')
            if self.skin.enableDQ and rt.skinOps.getVertexDQWeight(self.skin, i) > 1e-6:
                raise ValueError(f'顶点 {i} 正在使用双四元数，请先切换至线性蒙皮。')
        supports = {i: sorted(set(row).union(extra)) for i, row in self.before.items()}
        starts = positions(self.obj, ids, self.count)
        probes = bind_samples(self.obj, self.bones, supports, self.before, starts)
        if probes is None:
            probes = sample(self.obj, self.skin, ids, supports, self.count)
        self.vertices = {i: Vertex(p, self.before[i], probes[i], self.locked) for i, p in zip(ids, starts)}
        self.points = starts
        self.clamped = set()
        self.frame = str(rt.currentTime)
        watched = set(k for keys in supports.values() for k in keys)
        rt.LXDragWatch(rt.Array(self.obj, *(self.bones[k] for k in watched)))

    def begin(self):
        self.check()
        if not self.vertices or rt.LXDragPoseDirty or str(rt.currentTime) != self.frame:
            raise ValueError('姿势已改变，请重新选择顶点。')
        if any(different(self.before[i], row) for i, row in rows(self.skin, self.ids).items()):
            raise ValueError('权重已由其他操作修改，请重新读取。')
        self.written.clear()
        self.active = True

    def preview(self, deltas):
        if not self.active:
            self.begin()
        result, points, clamped = {}, [], set()
        limit = self.skin.bone_Limit
        for (i, v), delta in zip(self.vertices.items(), deltas, strict=True):
            row, p = v.solve(self.before[i], delta)
            if len(row) > limit:
                raise ValueError(f'顶点 {i} 超过 Skin 骨骼数限制，请先剔除影响或调整上限。')
            result[i] = row
            points.append(p)
            if math.dist(add(v.start, delta), p) > 1e-4:
                clamped.add(i)
        updates = {i: row for i, row in result.items() if different(row, self.current[i], 1e-7)}
        self.written.update(updates)
        with pymxs.undo(False):
            write(self.skin, updates)
        self.current, self.points, self.clamped = result, points, clamped

    def cancel(self):
        if self.active:
            self.active = False
            self.check()
            with pymxs.undo(False):
                write(self.skin, {i: self.before[i] for i in self.written}, verify=True)
            self.current = self.before
            self.points = [v.start for v in self.vertices.values()]
            self.clamped.clear()

    def revert(self, initial):
        self.begin()
        try:
            self.written.update(initial)
            with pymxs.undo(False):
                write(self.skin, initial, verify=True)
            self.current = initial
            self.points = positions(self.obj, self.ids, self.count)
            self.clamped.clear()
            self.finish()
        except Exception:
            self.cancel()
            raise

    def finish(self):
        if not self.active:
            return
        changed = {i: row for i, row in self.current.items() if different(row, self.before[i], 1e-7)}
        if not changed:
            self.cancel()
            return
        try:
            actual = positions(self.obj, self.ids, self.count)
            readback = rows(self.skin, self.ids)
            for (i, row), p, q in zip(self.current.items(), self.points, actual):
                if different(row, readback[i]) or math.dist(p, q) > max(.0005, math.dist(p, (0, 0, 0)) * .000005):
                    raise ValueError(f'顶点 {i} 的实际位置或权重与预览不符，已取消。')
            with transaction('LX 拖点权重映射'):
                self.history.record(self, {i: self.before[i] for i in changed}, changed)
            self.active = False
            self.current = self.before = readback
            self.points = actual
            for v, p in zip(self.vertices.values(), actual):
                v.start = p
        except Exception:
            self.cancel()
            raise

    def edit(self, bone, remove=False, amount=.05):
        self.check()
        if not self.ids or not rt.isValidNode(bone) or bone == self.obj:
            raise ValueError('请选择顶点和有效骨骼。')
        key = next((k for k, b in self.bones.items() if b == bone), None)
        if key in self.locked or (remove and key is None):
            raise ValueError('无法编辑锁定或不存在的影响。')
        adding = key is None
        old = rows(self.skin, range(1, self.count + 1) if adding else self.ids)
        if any(not row or abs(sum(row.values()) - 1) > 2e-5 for row in old.values()):
            raise ValueError('请先处理未归一化或未赋权的顶点。')
        try:
            with transaction('LX 剔除影响' if remove else 'LX 添加影响'):
                if adding:
                    rt.skinOps.addBone(self.skin, bone, 1)
                    rt.completeRedraw()
                    self.bones = bones(self.skin)
                    key = next((k for k, b in self.bones.items() if b == bone), None)
                    if key is None:
                        raise ValueError('Skin 拒绝加入该骨骼。')
                desired = dict(old)
                for i in self.ids:
                    row = dict(old[i])
                    if remove:
                        if key not in row:
                            continue
                        row.pop(key)
                    elif key in row:
                        continue
                    unlocked = sum(w for k, w in row.items() if k not in self.locked)
                    mass = 1 - sum(w for k, w in row.items() if k in self.locked)
                    if unlocked <= 1e-8:
                        raise ValueError(f'顶点 {i} 没有可分配的其他影响，请先添加或解锁。')
                    weight = 0 if remove else min(amount, mass)
                    desired[i] = {k: w if k in self.locked else w * (mass-weight) / unlocked
                                  for k, w in row.items() if k in self.locked or weight < mass}
                    if weight:
                        desired[i][key] = weight
                    if len(desired[i]) > self.skin.bone_Limit:
                        raise ValueError(f'顶点 {i} 已达到 Skin 影响上限，请先剔除或调整上限。')
                # Adding a bone may recalculate envelopes elsewhere in the mesh.
                now = rows(self.skin, old) if adding else old
                touched = {i for i in old if different(old[i], desired[i]) or different(old[i], now[i])}
                write(self.skin, {i: desired[i] for i in touched}, verify=True)
                actual = rows(self.skin, old)
                if any(different(desired[i], actual[i]) for i in old):
                    raise RuntimeError('Skin 自动包络修改了其他顶点，已停止。')
                if touched or adding:
                    self.history.record(self, {i: old[i] for i in touched}, {i: desired[i] for i in touched})
        except Exception:
            self.bones = bones(self.skin)
            with pymxs.undo(False):
                current = rows(self.skin, old)
                write(self.skin, {i: row for i, row in old.items() if different(row, current[i])}, verify=True)
            raise
        return key
