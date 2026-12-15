"""LX controls for picking Skin vertices and editing them in the Max viewport."""
from pathlib import Path
import time
import traceback

import pymxs
import qtmax
from pymxs import runtime as rt
from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDockWidget, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStyledItemDelegate, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)
from shiboken6 import isValid

from rig.theme import STYLE, apply_popup_palette
from .display import Display, color
from .handle import MoveHandle
from .skin import History, Session

ROOT = Path(__file__).resolve().parents[1]
_window = None
_history = None

STYLE_EXTRA = """
QLabel#title { color:#365a1a; font-size:18px; font-weight:700; }
QLabel#heading { font-size:13px; font-weight:600; color:#365a1a; }
QLabel#muted { color:#697662; }
QFrame#card { background-color:#f3f8ec; border-radius:9px; }
QPushButton#primary { background:#527d23; color:white; border:1px solid #527d23;
                      font-size:14px; font-weight:600; padding:10px; }
QPushButton#primary:hover { background:#436e1b; }
QPushButton#primary:disabled { background:#e9efdf; color:#718462; border-color:#dde7d3; }
QPushButton#primary:checked { background:#fff; color:#507522; }
QPushButton { padding:6px 9px; }
QTreeWidget::item { padding:6px 3px; }
QHeaderView::section { background:#f1f6e9; border:none; padding:6px; }
QSpinBox { min-width:52px; }
QCheckBox { padding:3px 1px; }
QCheckBox::indicator { width:12px; height:12px; border:1px solid #9aac89; border-radius:3px; background:white; }
QCheckBox::indicator:checked { background:#65982f; border:1px solid #527d23; }
QCheckBox::indicator:disabled { background:#e4e9df; border-color:#d3d9cc; }
"""


def label(text, name=''):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    return widget


def search_box():
    box = QComboBox()
    box.setEditable(True)
    box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
    box.completer().setFilterMode(Qt.MatchFlag.MatchContains)
    box.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    box.lineEdit().setPlaceholderText('搜索 Skin 骨骼')
    return box


def row(layout):
    line = QHBoxLayout()
    line.setSpacing(7)
    layout.addLayout(line)
    return line


class WeightBar(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        weight = index.data(Qt.ItemDataRole.UserRole) or 0.
        bar = QRectF(option.rect.adjusted(5, 0, -9, 0))
        bar.setTop(option.rect.center().y() - 3)
        bar.setHeight(7)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#dce6d5'))
        painter.drawRoundedRect(bar, 3, 3)
        if weight > 0:
            bar.setWidth(max(2., bar.width() * weight))
            painter.setBrush(QColor(*color(weight)))
            painter.drawRoundedRect(bar, 3, 3)
        painter.restore()


class WeightWindow(QDockWidget):
    def __init__(self, parent):
        super().__init__('LX · 拖点权重映射', parent)
        self.setObjectName('LXDragWeightsDock')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowIcon(QIcon(str(ROOT / '.lxtool/icon.png')))
        self.setMinimumWidth(354)
        self.setStyleSheet(STYLE + STYLE_EXTRA)
        self.session = self.handle = self.display = None
        self.busy = self.refresh_needed = False
        self.last_poll = self.last_stats = 0.
        self.last_selection = None
        self.extra = set()
        self.items = {}
        self.original = None
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        header = row(layout)
        logo = label('')
        logo.setPixmap(QPixmap(str(ROOT / '.lxtool/icon.png')).scaled(
            34, 34, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        header.addWidget(logo)
        header.addWidget(label('拖点权重映射', 'title'), 1)
        self.bind_button = self.button(header, '读取模型', self.bind)
        card = QFrame()
        card.setObjectName('card')
        info = QVBoxLayout(card)
        info.setContentsMargins(10, 7, 10, 7)
        info.setSpacing(4)
        self.model = label('选择带 Skin 的模型', 'heading')
        self.model.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        info.addWidget(self.model)
        self.summary = label('在修改面板选中 Skin，再读取模型。', 'muted')
        info.addWidget(self.summary)
        layout.addWidget(card)
        actions = row(layout)
        self.start = self.button(actions, '开始拖动', self.toggle)
        self.start.setObjectName('primary')
        self.start.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.start.setEnabled(False)
        self.cancel_button = self.button(actions, '还原本轮', self.cancel)
        self.cancel_button.setToolTip('还原从本次点击“开始拖动”以来的全部拖动。')
        self.cancel_button.setEnabled(False)
        self.quick = QCheckBox('选点后自动进入拖动')
        self.quick.setToolTip('完成一次点选或框选后直接显示移动轴。需要多次追加选点时可关闭。')
        layout.addWidget(self.quick)
        coords = row(layout)
        coords.addWidget(label('移动坐标', 'heading'))
        self.mode = QComboBox()
        for name, value in [('跟随 Max', 'max'), ('世界空间', 'world'), ('X 轴指向骨骼', 'bone')]:
            self.mode.addItem(name, value)
        coords.addWidget(self.mode, 1)
        self.direction = search_box()
        self.direction.hide()
        layout.addWidget(self.direction)
        self.mode.currentIndexChanged.connect(self.change_axis)
        self.direction.activated.connect(self.change_axis)
        self.direction.lineEdit().editingFinished.connect(self.choose_direction)
        self.center_info = label('', 'muted')
        self.center_info.hide()
        layout.addWidget(self.center_info)
        self.influence_title = label('影响骨骼', 'heading')
        layout.addWidget(self.influence_title)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.tree.setMinimumHeight(100)
        self.tree.setHeaderLabels(['骨骼', '权重', '占比'])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(1, 86)
        self.tree.setColumnWidth(2, 72)
        self.tree.setItemDelegateForColumn(2, WeightBar(self.tree))
        self.tree.currentItemChanged.connect(self.tree_choice)
        self.tree.itemDoubleClicked.connect(self.aim)
        self.tree.setToolTip('选中后可剔除影响，双击可将 X 轴指向该骨骼。')
        layout.addWidget(self.tree, 1)
        add = row(layout)
        self.pick = search_box()
        add.addWidget(self.pick, 1)
        self.amount = QSpinBox()
        self.amount.setRange(0, 99)
        self.amount.setValue(5)
        self.amount.setSuffix(' %')
        self.amount.setToolTip('添加时的初始权重。0% 只加入本次拖动的可用骨骼。')
        add.addWidget(self.amount)
        self.add_button = self.button(add, '添加影响', self.add_bone)
        edits = row(layout)
        self.scene_button = self.button(edits, '拾取场景骨骼并添加', self.pick_bone)
        self.remove_button = self.button(edits, '剔除选中影响', self.remove)
        self.remove_button.setToolTip('只从所选顶点移除，保留 Skin 骨骼。')
        for button in (self.add_button, self.scene_button, self.remove_button):
            button.setEnabled(False)
        draw = row(layout)
        draw.addWidget(label('视口绘制', 'heading'))
        draw.addStretch()
        self.options = []
        for text in ('连线', '高亮', '标注', '点位'):
            option = QCheckBox(text)
            option.setChecked(True)
            option.toggled.connect(self.refresh_draw)
            self.options.append(option)
            draw.addWidget(option)
        ramp = row(layout)
        ramp.addWidget(label('0%', 'muted'))
        gradient = QWidget()
        gradient.setFixedHeight(6)
        gradient.setStyleSheet('border-radius:3px;background:qlineargradient(x1:0,y1:0,x2:1,y2:0,'
                               'stop:0 #509dff,stop:.25 #27cbbd,stop:.5 #91d73c,stop:.75 #ffc02b,stop:1 #ff6343)')
        ramp.addWidget(gradient, 1)
        ramp.addWidget(label('100%', 'muted'))
        self.notice = label('在 Skin 中点选或框选顶点，按选择数量切换单点和多点。')
        self.notice.setWordWrap(True)
        self.notice.setMinimumHeight(40)
        layout.addWidget(self.notice)
        apply_popup_palette(self)
        qtmax.DisableMaxAcceleratorsOnFocus(self, True)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)

    def button(self, layout, text, action):
        b = QPushButton(text)
        b.setAutoDefault(False)
        b.clicked.connect(lambda: self.run(action))
        layout.addWidget(b)
        return b

    def message(self, text, error=False):
        self.notice.setStyleSheet('color:#a44e1f' if error else 'color:#516449')
        self.notice.setText(text)

    def run(self, action):
        if self.busy:
            return
        self.busy = True
        try:
            action()
        except Exception as exc:
            traceback.print_exc()
            try:
                self.stop()
            finally:
                self.message(str(exc), True)
        finally:
            self.busy = False

    def bind(self):
        self.stop()
        selected = list(rt.selection)
        if len(selected) != 1:
            raise ValueError('请选择一个有 Skin 的模型。')
        obj = selected[0]
        skins = [m for m in obj.modifiers if rt.classOf(m) == rt.Skin]
        if not skins:
            raise ValueError('所选模型没有 Skin 修改器。')
        skin = rt.modPanel.getCurrentObject()
        if skin not in skins:
            if len(skins) != 1:
                raise ValueError('请在修改面板明确选中要编辑的 Skin。')
            skin = skins[0]
        if rt.modPanel.getPinStack() and rt.modPanel.getCurrentObject() != skin:
            raise ValueError('请先取消其他对象的堆栈固定。')
        if not skin.enabled or not skin.always_deform:
            raise ValueError('请启用 Skin 和“始终变形”。')
        self.reset_model()
        self.original = (obj, skin, rt.subObjectLevel, skin.filter_vertices)
        with pymxs.undo(False):
            rt.execute('max modify mode')
            rt.modPanel.setCurrentObject(skin)
            skin.filter_vertices = True
            rt.subObjectLevel = 1
        self.session = Session(obj, skin, _history)
        self.model.setText(f'{obj.name}   /   {skin.name}')
        self.model.setToolTip(self.model.text())
        self.populate_bones()
        self.read()

    def populate_bones(self):
        for combo in (self.pick, self.direction):
            previous = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for key, b in self.session.bones.items():
                combo.addItem(f'{b.name}   ·   {key}', key)
            combo.setCurrentIndex(max(0, combo.findData(previous)))
            combo.blockSignals(False)

    def read(self):
        s = self.session
        selection = tuple(int(i) for i in rt.skinOps.getSelectedVertices(s.skin))
        if selection != self.last_selection:
            self.extra.clear()
        self.last_selection = selection
        self.clear_view()
        s.prepare(self.last_selection, self.extra)
        if not s.vertices:
            self.summary.setText('等待选择顶点')
            self.message('在 Skin 中点选或框选顶点，按选择数量切换单点和多点。')
            return
        self.display = Display(s)
        single = len(s.ids) == 1
        self.options[0].setEnabled(single)
        self.tree.headerItem().setText(1, '权重' if single else '平均权重')
        self.influence_title.setText('影响骨骼' if single else '影响骨骼并集')
        for key in self.display.keys:
            name = str(s.bones[key].name) + ('  · 锁定' if key in s.locked else '')
            item = QTreeWidgetItem(self.tree, [name, '', ''])
            item.setToolTip(0, name)
            item.setData(0, Qt.ItemDataRole.UserRole, key)
            self.items[key] = item
        if self.items:
            self.tree.setCurrentItem(next(iter(self.items.values())))
        self.start.setEnabled(True)
        self.add_button.setEnabled(True)
        self.scene_button.setEnabled(True)
        self.draw()
        if all(v.projection is None or v.projection.scale2 < 1e-16 for v in s.vertices.values()):
            self.message('当前姿势下可达位置重合。请弯曲关节、切到动作帧或添加影响。', True)
        else:
            self.message('点击“开始拖动”，用移动轴、吸附或坐标输入调整。')

    def clear_view(self):
        rt.LXDragData = None
        rt.LXDragStopWatch()
        self.display = None
        self.items = {}
        self.tree.clear()
        for button in (self.start, self.scene_button, self.add_button, self.remove_button):
            button.setEnabled(False)
        rt.setNeedsRedraw()

    def tree_choice(self, item, previous):
        key = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        self.remove_button.setEnabled(bool(key and self.session and key not in self.session.locked))

    def aim(self, item, column):
        self.direction.setCurrentIndex(self.direction.findData(item.data(0, Qt.ItemDataRole.UserRole)))
        self.mode.setCurrentIndex(2)
        self.change_axis()

    def choose_direction(self):
        if self.mode.currentData() == 'bone':
            self.change_axis()

    def direction_node(self):
        if self.mode.currentData() == 'bone' and self.session:
            return self.session.bones.get(self.direction.currentData())
        return None

    def change_axis(self, *args):
        directional = self.mode.currentData() == 'bone'
        self.direction.setVisible(directional)
        self.center_info.setVisible(directional)
        self.update_center()
        if self.handle and not self.busy:
            self.run(lambda: self.handle.align(self.mode.currentData(), self.direction_node()))

    def update_center(self):
        choice = str(rt.getCoordCenter())
        self.center_info.setText({'local': 'Max 轴点中心 · 各点独立朝向骨骼',
                                  'selection': 'Max 选择中心 · 共用选区朝向',
                                  'system': 'Max 变换坐标中心 · 共用移动轴'}.get(choice, choice))

    def edit(self, bone, remove=False):
        self.stop()
        s = self.session
        key = s.edit(bone, remove, self.amount.value() / 100.)
        self.populate_bones()
        if remove:
            self.extra.discard(key)
        else:
            self.extra.add(key)
        self.read()
        if key in self.items:
            self.tree.setCurrentItem(self.items[key])
        self.message('已从选中点剔除影响。' if remove else '已加入选中点，可拖动调整。')

    def add_bone(self):
        index = self.pick.findText(self.pick.currentText())
        if index < 0:
            raise ValueError('请从搜索结果中选中一个骨骼。')
        self.edit(self.session.bones[self.pick.itemData(index)])

    def pick_bone(self):
        self.stop()
        bone = rt.pickObject(message='拾取一根骨骼或辅助节点，右键取消。')
        if bone is not None and rt.isValidNode(bone):
            self.edit(bone)

    def remove(self):
        item = self.tree.currentItem()
        if item:
            self.edit(self.session.bones[item.data(0, Qt.ItemDataRole.UserRole)], True)

    def toggle(self):
        if self.handle:
            self.stop()
            self.message('已返回 Skin。点选或框选下一组顶点。')
            return
        s = self.session
        if not self.display:
            raise ValueError('请先选择 Skin 顶点。')
        s.check()
        if tuple(rt.skinOps.getSelectedVertices(s.skin)) != s.ids or rt.LXDragPoseDirty:
            self.read()
        if not s.vertices:
            return
        self.handle = MoveHandle(s, self.mode.currentData(), self.direction_node())
        self.start.setText('返回选点')
        self.timer.start(16)
        self.cancel_button.setEnabled(True)
        self.message('原生移动与吸附已就绪。橙框表示目标超出可达范围，拖动中右键取消。')
        self.draw()

    def cancel(self):
        if self.handle:
            self.session.cancel()
            self.session.revert(self.handle.initial)
            self.handle.align(self.mode.currentData(), self.direction_node())
            self.draw()
            self.message('已还原本轮拖动。')

    def stop(self, restore_selection=True):
        if self.handle:
            handle, self.handle = self.handle, None
            try:
                self.session.cancel()
            finally:
                handle.close(restore_selection)
                self.timer.start(100)
                self.cancel_button.setEnabled(False)
                self.start.setText('开始拖动')
                if restore_selection and self.display:
                    self.draw()

    def reset_model(self):
        self.stop()
        if self.original:
            obj, skin, level, vertex_filter = self.original
            self.original = None
            if rt.isValidNode(obj) and skin in list(obj.modifiers):
                with pymxs.undo(False):
                    skin.filter_vertices = vertex_filter
                    if rt.modPanel.getCurrentObject() == skin and level is not None:
                        rt.subObjectLevel = level
        self.session = None
        self.last_selection = None
        self.clear_view()
        self.model.setText('选择带 Skin 的模型')
        self.summary.setText('在修改面板选中 Skin，再读取模型。')

    def refresh_draw(self):
        if not self.busy:
            self.run(self.draw)

    def draw(self):
        if not self.display:
            return
        s = self.session
        totals = self.display.draw(s, *(o.isChecked() for o in self.options))
        now = time.monotonic()
        if s.active and now - self.last_stats < .05:
            return
        self.last_stats = now
        for key, total in totals.items():
            w = total / len(s.ids)
            item = self.items[key]
            item.setText(1, f'{w:.2%}')
            item.setData(2, Qt.ItemDataRole.UserRole, w)
        mode = f'单点  #{s.ids[0]}' if len(s.ids) == 1 else f'多点  {len(s.ids)} 个'
        count = sum(t > 0 for t in totals.values())
        self.summary.setText(f'{mode}    ·    {count} 根影响骨骼    ·    {len(s.clamped)} 个到达边界')

    def tick(self):
        if self.busy or self.session is None:
            return
        self.run(self.poll)

    def poll(self):
        s = self.session
        holding = bool(rt.theHold.Holding() or rt.mouse.buttonStates[0])
        if self.refresh_needed:
            if not holding:
                self.refresh_needed = False
                self.stop()
                if rt.isValidNode(s.obj) and rt.modPanel.getCurrentObject() == s.skin:
                    self.bind()
                else:
                    self.reset_model()
            return
        if not rt.isValidNode(s.obj) or s.skin not in list(s.obj.modifiers):
            self.reset_model()
            return
        if self.handle:
            if not rt.isValidNode(self.handle.node) or list(rt.selection) != [self.handle.node]:
                if not holding:
                    self.stop(False)
                    self.reset_model()
                return
            if rt.LXDragPoseDirty or str(rt.currentTime) != s.frame:
                self.stop()
                self.read()
                return
            if self.handle.update(holding, self.mode.currentData(), self.direction_node()):
                self.draw()
            if self.center_info.isVisible() and time.monotonic() - self.last_poll > .25:
                self.update_center()
                self.last_poll = time.monotonic()
            return
        if holding:
            return
        if rt.modPanel.getCurrentObject() != s.skin or list(rt.selection) != [s.obj]:
            self.reset_model()
            return
        ids = tuple(rt.skinOps.getSelectedVertices(s.skin))
        if ids != self.last_selection:
            self.read()
            if self.quick.isChecked() and self.display:
                self.toggle()
        elif self.display and (rt.LXDragPoseDirty or str(rt.currentTime) != s.frame):
            self.read()

    def keyPressEvent(self, event):
        if event.key() != Qt.Key.Key_Escape:
            return super().keyPressEvent(event)
        event.accept()
        if self.handle:
            self.run(self.stop)
        else:
            self.close()

    def closeEvent(self, event):
        global _window
        try:
            self.reset_model()
        finally:
            self.timer.stop()
            rt.LXDragStopWatch()
            rt.unregisterRedrawViewsCallback(rt.LXDragDraw)
            rt.redrawViews()
            _window = None
            super().closeEvent(event)


def native_preview():
    if _window and _window.handle and not _window.busy:
        _window.tick()


def scene_event(event):
    global _history
    if event in ('sceneUndo', 'sceneRedo'):
        if _history:
            _history.restore()
        if _window:
            _window.refresh_needed = True
    elif event == 'filePreSave':
        if _window:
            _window.stop()
    else:
        if _window:
            _window.close()
        _history = None


def show():
    global _window, _history
    if _window and isValid(_window):
        _window.show()
        _window.raise_()
        return
    rt.fileIn(str(ROOT / 'drag_weights/viewport.ms'), quiet=True)
    if _history is None:
        _history = History()
    tag = rt.Name('LXDragMapping')
    rt.callbacks.removeScripts(id=tag)
    for event in ('sceneUndo', 'sceneRedo', 'filePreSave', 'filePreOpen', 'systemPreNew', 'systemPreReset'):
        code = f'python.Execute "from drag_weights.window import scene_event; scene_event(\'{event}\')"'
        rt.callbacks.addScript(rt.Name(event), code, id=tag)
    main = qtmax.GetQMaxMainWindow()
    _window = WeightWindow(main)
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, _window)
    _window.setFloating(True)
    bounds = main.screen().availableGeometry()
    _window.resize(402, min(700, max(360, bounds.height() - 72)))
    frame = main.frameGeometry()
    x = min(bounds.right() - _window.width() - 12, frame.right() - _window.width() - 40)
    y = min(bounds.bottom() - _window.height() - 12, frame.top() + 100)
    _window.move(max(bounds.left(), x), max(bounds.top() + 32, y))
    _window.show()
    _window.raise_()
    if len(rt.selection) == 1 and any(rt.classOf(m) == rt.Skin for m in rt.selection[0].modifiers):
        _window.run(_window.bind)
