"""Skin I/O and native edit-envelope undo. Vertex and bone IDs are 1-based."""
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
    return a.keys() != b.keys() or any(
        (v == 0.) != (b[k] == 0.) or not math.isclose(v, b[k], rel_tol=0., abs_tol=tolerance)
        for k, v in a.items())


def zero_groups(skin, groups):
    """Set real zero slots in Skin. ReplaceVertexWeights alone discards them."""
    selected = tuple(rt.skinOps.getSelectedVertices(skin))
    active = int(rt.skinOps.getSelectedBone(skin) or 0)
    try:
        for key, ids in groups.items():
            rt.skinOps.selectVertices(skin, rt.Array(*ids))
            rt.skinOps.selectBone(skin, key)
            if not rt.skinOps.setWeight(skin, 0.):
                raise RuntimeError('Skin 无法保留零权重。')
    finally:
        rt.skinOps.selectVertices(skin, rt.Array(*selected))
        if active:
            rt.skinOps.selectBone(skin, active)


def write(skin, changes, verify=False, evaluate=None):
    if not changes:
        return
    batch = []
    zeros = {}
    for vertex, row in changes.items():
        if not row or abs(sum(row.values()) - 1) > 2e-5 or not all(0 <= v <= 1.00001 for v in row.values()):
            raise ValueError(f'顶点 {vertex} 的权重无法归一化。')
        batch.extend((vertex, len(row)))
        batch.extend(row)
        missing = [k for k, value in row.items() if value == 0.]
        if missing:
            # Seed slots before zeroing each group. Scaling all nonzero values
            # equally preserves their ratios when Skin normalizes the result.
            for key in missing:
                zeros.setdefault(key, []).append(vertex)
            batch.extend(v * .999 if v else .001 / len(missing) for v in row.values())
        else:
            batch.extend(row.values())
    rt.LXDragWrite(skin, rt.Array(*batch))
    if zeros:
        zero_groups(skin, zeros)
    if verify:
        if evaluate is not None:
            # When picking, redraw is suppressed. Evaluate Skin explicitly so
            # normalized weights refer to the new slots, not their old indices.
            mesh = rt.snapshotAsMesh(evaluate)
            rt.delete(mesh)
        else:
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


def remember(skin):
    # ReplaceVertexWeights alone doesn't put a restore record on the Max hold.
    # A zero increment asks Skin to capture the selected weights. Redo then
    # captures the completed batch, with no Python references in Max history.
    if not rt.theHold.Holding() or rt.modPanel.getCurrentObject() != skin or rt.subObjectLevel != 1:
        raise ValueError('请在 Skin 的编辑封套模式下操作。')
    if not rt.skinOps.addWeight(skin, 0.):
        raise RuntimeError('Skin 未能创建撤销记录，已停止。')


def bind_samples(obj, skin, influences, supports, weights, starts):
    """Compute unit influences without changing the modifier panel or selection.

    Object offsets, special stretch controllers, or an upstream modifier can
    change the bind calculation. Reject unverified transformations before moving any points.
    """
    base = obj.baseObject
    kind = str(rt.classOf(base)).lower()
    try:
        stacked = len(obj.modifiers) > 1 and obj.modifiers[0] == skin
        if not stacked:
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
            row = weights[i]
            if stacked:
                # Recover Skin's input point after upstream modifiers from the
                # weighted affine transform, without switching out of envelopes.
                axes = []
                for attr in ('row1', 'row2', 'row3', 'row4'):
                    axis = blend((vec(getattr(transforms[k], attr)) for k in row), row.values())
                    axes.append(rt.Point3(*axis))
                mixed = rt.Matrix3(*axes)
                if abs(rt.dot(axes[0],rt.cross(axes[1],axes[2]))) < 1e-8:
                    return None
                p = rt.Point3(*expected) * rt.inverse(mixed)
            else:
                p = get(base, i)
            poses = {k: vec(p * transforms[k]) for k in keys}
            predicted = blend((poses[k] for k in row), row.values())
            if math.dist(predicted, expected) > max(1e-4, 5e-6 * math.dist(expected, (0, 0, 0))):
                return None
            samples[i] = poses
        return samples
    except (RuntimeError, AttributeError, TypeError):
        return None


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
        total = sum(weights)
        for key, w in zip(self.keys, weights):
            result[key] = w * self.mass / total
        return result, blend((self.endpoints[k] for k in result), result.values())


class Session:
    def __init__(self, obj, skin):
        self.obj = obj
        self.skin = skin
        self.count = int(rt.skinOps.getNumberVertices(skin))
        self.bones = bones(skin)
        self.locked = locked_ids(obj, self.bones)
        self.ids = ()
        self.vertices = {}
        self.before = {}
        self.current = {}
        self.active = False
        self.written = set()
        self.frame = ''
        self.points = []
        self.clamped = set()
        self.drag_error = ''

    def check(self):
        if not rt.isValidNode(self.obj) or self.skin not in list(self.obj.modifiers):
            raise ValueError('模型或 Skin 已改变，请重新读取。')
        if rt.modPanel.getCurrentObject() != self.skin or rt.subObjectLevel != 1 or list(rt.selection) != [self.obj]:
            raise ValueError('请在当前模型的编辑封套模式下操作。')
        if rt.skinOps.getNumberVertices(self.skin) != self.count or bones(self.skin) != self.bones:
            raise ValueError('拓扑或骨骼列表已改变，请重新读取。')

    def prepare(self, ids):
        self.check()
        self.ids = tuple(ids)
        self.before = rows(self.skin, self.ids)
        self.current = self.before
        self.vertices = {}
        if not ids:
            return
        self.drag_error = ''
        for i, row in self.before.items():
            if (not row or not math.isclose(sum(row.values()), 1., abs_tol=2e-5) or
                    rt.skinOps.isUnNormalizeVertex(self.skin, i) or rt.skinOps.isRigidVertex(self.skin, i)):
                raise ValueError(f'顶点 {i} 需要归一化、非刚性 Skin 权重。')
            if self.skin.enableDQ and rt.skinOps.getVertexDQWeight(self.skin, i) > 1e-6:
                raise ValueError(f'顶点 {i} 正在使用双四元数，请先切换至线性蒙皮。')
        supports = {i: sorted(row) for i, row in self.before.items()}
        starts = positions(self.obj, ids, self.count)
        probes = bind_samples(self.obj, self.skin, self.bones, supports, self.before, starts)
        if probes is None:
            self.drag_error = '无法验证绑定姿势。可使用权重工具，请检查 Skin 前后的修改器。'
        else:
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

    def commit(self, desired, title, expected=None):
        self.check()
        if tuple(rt.skinOps.getSelectedVertices(self.skin)) != self.ids:
            raise ValueError('选择已更改，请重新操作。')
        current = rows(self.skin, self.ids)
        if any(different(current[i], row) for i, row in self.before.items()):
            raise ValueError('权重已变动，请重新读取模型。')
        if not any(different(row, self.before[i], 1e-7) for i, row in desired.items()):
            return
        with transaction(title):
            remember(self.skin)
            write(self.skin, desired, verify=True)
            if expected is not None:
                for index, p, q in zip(self.ids, expected, positions(self.obj, self.ids, self.count), strict=True):
                    if math.dist(p,q) > max(.0005, math.dist(p,(0,0,0)) * .000005):
                        raise ValueError(f'顶点 {index} 的位置与预览不符，已取消。')

    def average(self):
        from .weights import average
        self.commit(average(self.before, self.locked, self.skin.bone_Limit), 'LX 平均选中权重')

    def clean_zeros(self):
        desired = {i: {k: w for k, w in row.items() if w != 0. or k in self.locked}
                   for i, row in self.before.items()}
        count = sum(len(self.before[i]) - len(row) for i, row in desired.items())
        if count:
            self.commit(desired, 'LX 清除 0 影响骨骼')
        return count

    def finish(self):
        if not self.active:
            return
        try:
            if not self.written:
                return
            # Restore the pre-drag state without displaying it. Do not hold Max
            # open between input events or replay SkinOps from an undo callback.
            desired = self.current
            with pymxs.undo(False), pymxs.redraw(False):
                write(self.skin, {i: self.before[i] for i in self.written})
                positions(self.obj, self.ids, self.count)
            self.commit(desired, 'LX 拖点权重映射', self.points)
            self.current = self.before = rows(self.skin, self.ids)
            for v, p in zip(self.vertices.values(), self.points):
                v.start = p
        except Exception:
            self.cancel()
            raise
        finally:
            self.active = False

    def native(self, command, *args):
        self.check()
        if not self.ids or tuple(rt.skinOps.getSelectedVertices(self.skin)) != self.ids:
            raise ValueError('请先选择顶点。')
        with transaction('LX 封套权重工具'):
            result = getattr(rt.skinOps, command)(self.skin, *args)
            if result is False:
                raise ValueError('Skin 没有完成操作，请检查选点、骨骼和复制缓冲区。')
            rt.redrawViews()
            retained = {}
            for i, row in rows(self.skin, self.ids).items():
                if not row or not math.isclose(sum(row.values()), 1., abs_tol=2e-5):
                    raise ValueError(f'顶点 {i} 未返回有效权重，已取消。')
                if any(abs(row.get(k, 0.) - self.before[i].get(k, 0.)) > 2e-5 for k in self.locked):
                    raise ValueError('操作会改变锁定影响，已取消。')
                missing = self.before[i].keys() - row.keys()
                if missing:
                    if len(missing) + len(row) > self.skin.bone_Limit:
                        raise ValueError(f'顶点 {i} 无法保留全部影响，请先手动清理或调整上限。')
                    retained[i] = {**row, **dict.fromkeys(missing, 0.)}
            write(self.skin, retained, verify=True)

    def edit(self, bone, remove=False, amount=.05):
        self.check()
        if tuple(rt.skinOps.getSelectedVertices(self.skin)) != self.ids:
            raise ValueError('选区已改变，请重新选择。')
        if not self.ids or not rt.isValidNode(bone) or bone == self.obj:
            raise ValueError('请选择顶点和有效骨骼。')
        key = next((k for k, b in self.bones.items() if b == bone), None)
        if key in self.locked or (remove and key is None):
            raise ValueError('无法编辑锁定或不存在的影响。')
        adding = key is None
        old = rows(self.skin, range(1, self.count + 1) if adding else self.ids)
        if any(not row or not math.isclose(sum(row.values()), 1., abs_tol=2e-5) for row in old.values()):
            raise ValueError('请先处理未归一化或未赋权的顶点。')
        try:
            with transaction('LX 剔除影响' if remove else 'LX 添加影响'):
                remember(self.skin)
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
                        if row.pop(key) == 0.:
                            desired[i] = row
                            continue
                    elif key in row:
                        continue
                    elif amount == 0:
                        if len(row) >= self.skin.bone_Limit:
                            raise ValueError(f'顶点 {i} 已达到 Skin 影响上限，请先清除 0 影响或调整上限。')
                        desired[i] = {**row, key: 0.}
                        continue
                    unlocked = sum(w for k, w in row.items() if k not in self.locked)
                    mass = 1 - sum(w for k, w in row.items() if k in self.locked)
                    if unlocked <= 1e-8:
                        raise ValueError(f'顶点 {i} 没有可分配的其他影响，请先添加或解锁。')
                    weight = 0 if remove else min(amount, mass)
                    desired[i] = {k: w if k in self.locked else w * (mass-weight) / unlocked
                                  for k, w in row.items()}
                    if not remove:
                        desired[i][key] = weight
                    if len(desired[i]) > self.skin.bone_Limit:
                        raise ValueError(f'顶点 {i} 已达到 Skin 影响上限，请先剔除或调整上限。')
                # Adding a bone may recalculate envelopes elsewhere in the mesh.
                now = rows(self.skin, old) if adding else old
                touched = {i for i in old if different(old[i], desired[i]) or different(old[i], now[i])}
                write(self.skin, {i: desired[i] for i in touched.union(self.ids)}, verify=True,
                      evaluate=self.obj)
                actual = rows(self.skin, old)
                if any(different(desired[i], actual[i]) for i in old):
                    raise RuntimeError('Skin 自动包络修改了其他顶点，已停止。')
        except Exception:
            self.bones = bones(self.skin)
            with pymxs.undo(False):
                current = rows(self.skin, old)
                write(self.skin, {i: row for i, row in old.items() if different(row, current[i])},
                      verify=True, evaluate=self.obj)
            raise
        return key
