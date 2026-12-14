"""Use the Max Move command for axes, type-in, axis constraints and snapping."""
from itertools import repeat
import time

import pymxs
from pymxs import runtime as rt

from .skin import vec
from .solver import basis, blend, dot, sub


def center(points):
    # Max selection center is the center of the selection's bounding box.
    return tuple((min(axis) + max(axis)) * .5 for axis in zip(*points))


class MoveHandle:
    def __init__(self, session, mode, direction):
        self.session = session
        self.initial = session.before
        self.node = None
        self.last = None
        self.last_sample = 0.
        self.old_mode = str(rt.toolMode.commandMode)
        self.old_level = rt.subObjectLevel
        self.old_ref = None
        self.pinned_here = False
        try:
            with pymxs.undo(False), pymxs.animate(False):
                rt.subObjectLevel = 0
                if rt.modPanel.isPinStackEnabled() and not rt.modPanel.getPinStack():
                    rt.modPanel.setPinStack(True)
                    self.pinned_here = rt.modPanel.getPinStack()
                self.node = rt.Point(name=rt.uniqueName('LX_WeightHandle_'), size=6.,
                                     constantScreenSize=True, centerMarker=True, cross=False,
                                     drawOnTop=True, wireColor=rt.Color(134, 184, 61))
                self.node.renderable = False
                rt.select(self.node)
                rt.execute('max move')
                self.old_ref = rt.getRefCoordSys()
                self.old_center = rt.getCoordCenter()
                self.align(mode, direction)
                rt.setTransformLockFlags(self.node, rt.execute('#{4..9}'))
                rt.LXDragTrackHandle(self.node)
        except Exception:
            self.close()
            raise

    def align(self, mode, direction):
        self.origin = center(self.session.points)
        prior_frame = getattr(self, 'frame', None)
        self.frame = None
        self.frames = None
        with pymxs.undo(False), pymxs.animate(False):
            coord_center = rt.getCoordCenter()
            if mode == 'bone':
                endpoint = vec(direction.transform.row4)
                self.frame = basis(self.origin, endpoint, prior_frame)
                self.frames = [basis(p, endpoint, self.frame) for p in self.session.points]
                tm = rt.Matrix3(*(rt.Point3(*v) for v in (*self.frame, self.origin)))
                self.node.transform = tm
                rt.setRefCoordSys(rt.Name('local'))
            else:
                self.node.transform = rt.transMatrix(rt.Point3(*self.origin))
                rt.setRefCoordSys(rt.Name('world') if mode == 'world' else self.old_ref)
            rt.setCoordCenter(coord_center)
        self.last = vec(self.node.transform.row4)
        self.origin = self.last
        self.last_sample = 0.

    def deltas(self, delta):
        if self.frame and str(rt.getCoordCenter()) == 'local':
            components = tuple(dot(delta, axis) for axis in self.frame)
            return (blend(frame, components) for frame in self.frames)
        return repeat(delta, len(self.session.ids))

    def update(self, holding, mode, direction):
        if not rt.isValidNode(self.node):
            raise ValueError('移动控制点已删除，请重新选点。')
        position = vec(self.node.transform.row4)
        if position != self.last:
            if holding and time.monotonic() - self.last_sample < .012:
                return False
            self.session.preview(self.deltas(sub(position, self.origin)))
            self.last = position
            self.last_sample = time.monotonic()
            if holding:
                return True
        if self.session.active and not holding:
            self.session.finish()
            self.align(mode, direction)
            return True
        return False

    def close(self, restore_selection=True):
        with pymxs.undo(False), pymxs.animate(False):
            rt.deleteAllChangeHandlers(id=rt.Name('LXDragNativeMove'))
            s = self.session
            restore = restore_selection and rt.isValidNode(s.obj) and s.skin in list(s.obj.modifiers)
            try:
                if restore:
                    rt.select(s.obj)
            finally:
                if self.node is not None and rt.isValidNode(self.node):
                    rt.delete(self.node)
                self.node = None
                if self.pinned_here:
                    rt.modPanel.setPinStack(False)
            if self.old_ref is not None:
                rt.setRefCoordSys(self.old_ref)
                rt.setCoordCenter(self.old_center)
            if self.old_mode in ('select', 'rotate', 'scale', 'move'):
                rt.execute('max ' + self.old_mode)
            if restore:
                if rt.modPanel.getCurrentObject() != s.skin:
                    rt.execute('max modify mode')
                    rt.modPanel.setCurrentObject(s.skin)
                if self.old_level:
                    rt.subObjectLevel = self.old_level
                rt.skinOps.selectVertices(s.skin, rt.Array(*s.ids))
