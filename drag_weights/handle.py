"""Viewport move axes for Skin. No scene nodes, selection changes or Win32 hooks."""
import ctypes
from ctypes import wintypes as W
from itertools import repeat
import math
import os
import time

from pymxs import runtime as rt
from PySide6.QtCore import QPointF, Qt, QRect, QPoint, QEvent
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPainterPathStroker, QPen, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from .skin import vec
from .solver import add, basis, blend, dot, mul, sub, unit
from .weights import hit_axis

WORLD = ((1.,0.,0.), (0.,1.,0.), (0.,0.,1.))
COLORS = ('#ff6259', '#88dc45', '#52a9ff')
C = 100
_user = ctypes.WinDLL('user32')
_user.ClientToScreen.argtypes = [W.HWND, ctypes.POINTER(W.POINT)]
_user.GetClientRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
_user.GetForegroundWindow.restype = W.HWND
_user.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]


def center(points):
    return tuple((min(axis) + max(axis)) * .5 for axis in zip(*points))


def screen(p):
    q = rt.LXDragProject(rt.Point3(*p))
    return q.x, q.y


def ray(xy):
    r = rt.mapScreenToWorldRay(rt.Point2(*xy), applyUIScaling=False)
    return vec(r.pos), vec(r.dir)


def intersection(xy, origin, normal):
    p, d = ray(xy)
    length = dot(d, normal)
    if abs(length) < 1e-6:
        raise ValueError('当前视角与移动平面平行，请旋转视图。')
    return add(p, mul(d, dot(sub(origin, p), normal) / length))


class MoveHandle:
    def __init__(self, session, mode, direction):
        self.session = session
        self.initial = session.before
        self.frames = None
        self.frame = None
        self.axis = None
        self.align(mode, direction)

    def align(self, mode, direction):
        self.origin = center(self.session.points)
        self.mode = mode
        self.frames = None
        if mode == 'bone':
            if direction is None or not rt.isValidNode(direction):
                raise ValueError('请先选择方向骨骼。')
            endpoint = vec(direction.transform.row4)
            self.frame = basis(self.origin, endpoint, self.frame)
            self.frames = [basis(p, endpoint, self.frame) for p in self.session.points]
        elif mode == 'world':
            self.frame = WORLD
        else:
            tm = rt.getTransformAxis(self.session.obj, 0)
            self.frame = tuple(unit(vec(v)) for v in (tm.row1, tm.row2, tm.row3))

    def deltas(self, delta):
        if self.frames and str(rt.getCoordCenter()) == 'local':
            components = tuple(dot(delta, axis) for axis in self.frame)
            return (blend(frame, components) for frame in self.frames)
        return repeat(delta, len(self.session.ids))

    def press(self, axis, xy):
        if rt.theHold.Holding():
            raise ValueError('请先完成当前 Max 操作。')
        self.axis = axis
        self.last = None
        self.last_sample = 0.
        self.start = xy
        view = unit(vec(rt.inverse(rt.getViewTM()).row3))
        if axis == 'screen':
            self.normal = view
        elif isinstance(axis, tuple):
            self.normal = self.frame[3-sum(axis)]
        else:
            v = self.frame[axis]
            self.normal = sub(view, mul(v, dot(v, view)))
        self.anchor = intersection(xy, self.origin, self.normal)

    def move(self, xy, final=False):
        if xy == self.last or (self.last is None and math.dist(xy,self.start) < 2):
            return False
        now = time.monotonic()
        if not final and now - self.last_sample < .015:
            return False
        self.last_sample = now
        snap = rt.LXDragSnap(int(xy[0]), int(xy[1])) if rt.snapMode.active else None
        if snap is not None:
            delta = sub(vec(snap), self.origin)
        else:
            delta = sub(intersection(xy, self.origin, self.normal), self.anchor)
        if isinstance(self.axis, int):
            v = self.frame[self.axis]
            delta = mul(v, dot(delta, v))
        elif isinstance(self.axis, tuple):
            delta = sub(delta, mul(self.normal, dot(delta, self.normal)))
        self.session.preview(self.deltas(delta))
        self.last = xy
        return True


class Axes(QWidget):
    """Small non-activating, masked mouse target. The rest belongs to Skin."""
    def __init__(self, owner):
        flags = Qt.WindowType
        super().__init__(owner, flags.Tool | flags.FramelessWindowHint | flags.WindowDoesNotAcceptFocus |
                        flags.NoDropShadowWindowHint)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setFixedSize(C*2+1, C*2+1)
        self.pressed = False
        self.hot = None
        self.last_shape = None
        self.planes = {}
        self.setObjectName('LXEnvelopeMoveAxes')
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setStyleSheet('QWidget#LXEnvelopeMoveAxes { background:transparent; }')

    def sync(self):
        h = self.owner.handle
        if not h or self.pressed:
            return
        app = QApplication.instance()
        hwnd = int(rt.viewport.getHWnd())
        rect, corner = W.RECT(), W.POINT()
        if (not self.owner.isVisible() or self.owner.isMinimized() or
                app.activeModalWidget() or app.activePopupWidget() or app.keyboardModifiers() != Qt.KeyboardModifier.NoModifier or
                not _user.GetClientRect(hwnd, ctypes.byref(rect)) or
                not _user.ClientToScreen(hwnd, ctypes.byref(corner))):
            self.hide()
            return
        pid = W.DWORD()
        _user.GetWindowThreadProcessId(_user.GetForegroundWindow(), ctypes.byref(pid))
        if pid.value != os.getpid():
            self.hide()
            return
        p = h.origin
        x, y = screen(p)
        if not (0 <= x < rect.right and 0 <= y < rect.bottom):
            self.hide()
            return
        host = self.owner.host
        self.ratio = host.devicePixelRatioF()
        base = W.POINT()
        if not _user.ClientToScreen(int(host.winId()), ctypes.byref(base)):
            self.hide()
            return
        pos = host.mapToGlobal(QPoint(0,0)) + QPoint(round((corner.x+x-base.x)/self.ratio),
                                                     round((corner.y+y-base.y)/self.ratio))
        if self.owner.frameGeometry().contains(pos) and self.owner.isFloating():
            self.hide()
            return
        self.reference = x, y
        self.hwnd = hwnd
        self.move(pos - QPoint(C,C))
        self.rest_position = self.pos()
        size = float(rt.getScreenScaleFactor(rt.Point3(*p))) * 78 * self.ratio / max(1,rect.right)
        tips = []
        for axis in h.frame:
            tx, ty = screen(add(p, mul(axis,size)))
            dx, dy = (tx-x)/self.ratio, (ty-y)/self.ratio
            tips.append((dx, dy))
        scale = 76. / max(1., *(math.hypot(dx, dy) for dx, dy in tips))
        tips = [(round(x*scale), round(y*scale)) for x, y in tips]
        crop = QRect(C-round(x/self.ratio),C-round(y/self.ratio),
                     round(rect.right/self.ratio),round(rect.bottom/self.ratio))
        crop = crop.intersected(self.rect())
        if self.last_shape != (tips, crop):
            self.tips = tips
            self.last_shape = (tips,crop)
            self.shape(crop)
        if not self.isVisible():
            self.show()

    def shape(self, crop):
        outline = QPainterPath()
        outline.setFillRule(Qt.FillRule.WindingFill)
        outline.addEllipse(QPointF(C,C),8,8)
        lines = QPainterPath()
        for x,y in self.tips:
            if math.hypot(x,y) >= 14:
                lines.moveTo(C,C)
                lines.lineTo(C+x,C+y)
        stroke = QPainterPathStroker()
        stroke.setWidth(14)
        outline = outline.united(stroke.createStroke(lines))
        self.planes.clear()
        for i,j in ((0,1),(0,2),(1,2)):
            u, v = (QPointF(*self.tips[k]) for k in (i,j))
            if abs(u.x()*v.y()-u.y()*v.x()) < 2100:
                continue
            path = QPainterPath()
            for a,b in ((.18,.18),(.37,.18),(.37,.37),(.18,.37)):
                p = QPointF(C,C)+u*a+v*b
                if path.elementCount():
                    path.lineTo(p)
                else:
                    path.moveTo(p)
            path.closeSubpath()
            self.planes[i,j] = path
            outline = outline.united(path)
        self.setMask(QRegion(outline.toFillPolygon().toPolygon(),Qt.FillRule.WindingFill).intersected(QRegion(crop)))
        self.update()

    def paintEvent(self, event):
        if not self.last_shape:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillRect(self.rect(),QColor(0,0,0,1))
            for key,path in self.planes.items():
                c = QColor('#ffe568' if self.hot==key else COLORS[3-sum(key)])
                p.setPen(QPen(c,1.3))
                c.setAlpha(115)
                p.setBrush(c)
                p.drawPath(path)
            for i,(x,y) in enumerate(self.tips):
                length = math.hypot(x,y)
                if length < 14:
                    continue
                p.save()
                p.translate(C,C)
                p.rotate(math.degrees(math.atan2(y,x)))
                col = QColor('#ffe568' if self.hot==i else COLORS[i])
                p.setPen(QPen(QColor(20,26,30,205),4.8))
                p.drawLine(0,0,int(length),0)
                p.setPen(QPen(col,2.6))
                p.drawLine(0,0,int(length)-3,0)
                path = QPainterPath(QPointF(length+3,0))
                path.lineTo(length-9,5)
                path.lineTo(length-9,-5)
                path.closeSubpath()
                p.fillPath(path,col)
                p.restore()
            p.setPen(QPen(QColor('#182318'),1.6))
            p.setBrush(QColor('#ffe568' if self.hot=='screen' else '#f6fff2'))
            p.drawEllipse(QPointF(C,C),6,6)
        finally:
            p.end()

    def hit(self, pt):
        for key,path in self.planes.items():
            if path.contains(pt):
                return key
        return hit_axis((pt.x()-C,pt.y()-C),(0,0),self.tips)

    def follow(self):
        # Follow the reachable position. Pointer deltas stay relative to the
        # original press even as the overlay moves under the mouse.
        if not self.isVisible() or not self.last_shape:
            return
        x, y = screen(center(self.owner.session.points))
        self.move(self.rest_position + QPoint(round((x-self.reference[0])/self.ratio),
                                              round((y-self.reference[1])/self.ratio)))

    def coords(self, event):
        p = event.position() + QPointF(self.pos() - self.rest_position)
        return (self.reference[0]+(p.x()-C)*self.ratio, self.reference[1]+(p.y()-C)*self.ratio)

    def mousePressEvent(self, event):
        if event.button()==Qt.MouseButton.RightButton and self.pressed:
            self.owner.run(self.owner.abort_drag)
            return
        if event.button()!=Qt.MouseButton.LeftButton or not self.owner.handle:
            return
        axis = self.hit(event.position())
        if axis is not None:
            self.owner.run(lambda: self.owner.begin_drag(axis, self.coords(event)))

    def mouseMoveEvent(self, event):
        if self.pressed:
            self.owner.run(lambda: self.owner.drag(self.coords(event), False))
        elif self.last_shape:
            self.hot = self.hit(event.position())
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button()==Qt.MouseButton.LeftButton and self.pressed:
            self.owner.run(lambda: self.owner.drag(self.coords(event), True))

    def leaveEvent(self, event):
        self.hot = None
        self.update()

    def event(self, event):
        if (event.type() == QEvent.Type.UngrabMouse and getattr(self,'pressed',False)
                and not self.owner.busy):
            self.owner.run(self.owner.abort_drag)
        return super().event(event)
