"""Temporary scene selection for picking influences from Max or Scene Explorer."""
import pymxs
from pymxs import runtime as rt

from .skin import Session


def is_influence(node, known):
    if node in known:
        return True
    kind = str(rt.classOf(node)).lower()
    return (kind in ('bonegeometry', 'biped_object', 'catbone') or
            rt.superClassOf(node) in (rt.Helper, rt.Shape) or
            bool(getattr(node, 'boneEnable', False)))


class BonePicker:
    def __init__(self, session, remove):
        self.obj, self.skin, self.ids = session.obj, session.skin, session.ids
        self.count, self.remove = session.count, remove
        self.command = rt.toolMode.commandMode
        self.select_filter = rt.getSelectFilter()
        self.pinned = rt.modPanel.getPinStack()
        self.changed = []
        known = set(session.bones.values())
        self.nodes = {node for node in rt.objects
                      if node != self.obj and is_influence(node, known)}

    def change(self, target, attr, value):
        before = getattr(target, attr)
        if before != value:
            self.changed.append((target, attr, before))
            setattr(target, attr, value)

    def start(self):
        with pymxs.undo(False), pymxs.redraw(False):
            if self.pinned:
                rt.modPanel.setPinStack(False)
            rt.setSelectFilter(1)  # All, including helpers and bones.
            self.wait()
            for category in ('bones', 'helpers', 'shapes'):
                self.change(rt.hideByCategory, category, False)
            for node in self.nodes:
                self.change(node.layer, 'isHidden', False)
                self.change(node.layer, 'isFrozen', False)
                self.change(node, 'isNodeHidden', False)
                self.change(node, 'isNodeFrozen', False)
        rt.redrawViews()

    def wait(self):
        rt.subObjectLevel = 0
        rt.clearSelection()
        self.obj.isNodeHidden = True
        rt.execute('max select')

    def resume(self):
        if not rt.isValidNode(self.obj):
            raise ValueError('模型已不存在，已停止拾取。')
        self.obj.isNodeHidden = False
        if self.skin not in list(self.obj.modifiers):
            raise ValueError('Skin 已移除，已停止拾取。')
        rt.select(self.obj)
        rt.execute('max modify mode')
        rt.modPanel.setCurrentObject(self.skin)
        rt.subObjectLevel = 1
        if rt.skinOps.getNumberVertices(self.skin) != self.count:
            raise ValueError('顶点数已改变，已停止拾取。')
        rt.skinOps.selectVertices(self.skin, rt.Array(*self.ids))

    def apply(self, node, amount):
        # Leave the native selection open between clicks, but synchronously
        # re-enter the saved Skin context for each isolated undoable edit.
        with pymxs.redraw(False):
            with pymxs.undo(False):
                rt.clearSelection()
                if node not in self.nodes or not rt.isValidNode(node):
                    raise ValueError('请点击骨骼或辅助节点。')
                self.resume()
            try:
                session = Session(self.obj, self.skin)
                session.ids = self.ids
                session.edit(node, self.remove, amount)
            finally:
                with pymxs.undo(False):
                    self.wait()
        rt.redrawViews()

    def finish(self):
        with pymxs.undo(False), pymxs.redraw(False):
            rt.clearSelection()
            for target, attr, value in reversed(self.changed):
                try:
                    setattr(target, attr, value)
                except (RuntimeError, ReferenceError):
                    pass  # A picked node or its layer may have been deleted.
            self.changed.clear()
            rt.setSelectFilter(self.select_filter)
            self.resume()
            if self.pinned:
                rt.modPanel.setPinStack(True)
            rt.toolMode.commandMode = self.command
        rt.redrawViews()
