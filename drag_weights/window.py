"""LX controls for picking Skin vertices and editing them in the Max viewport."""
from pathlib import Path
import time
import traceback

import pymxs
import qtmax
from pymxs import runtime as rt
from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QDockWidget, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStyledItemDelegate, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)
from shiboken6 import isValid

from rig.theme import STYLE, apply_popup_palette
from .display import Display, color
from .handle import Axes, MoveHandle
from .picking import BonePicker
from .skin import Session
from .solver import blend

ROOT = Path(__file__).resolve().parents[1]
_window = None
_copied = 0

STYLE_EXTRA = """
QLabel#title { color:#365a1a; font-size:18px; font-weight:700; }
QLabel#heading { font-size:13px; font-weight:600; color:#365a1a; }
QLabel#muted { color:#697662; }
QFrame#card { background-color:#f3f8ec; border-radius:9px; }
QPushButton#weight { padding:5px 2px; font-weight:600; color:#385920; background-color:#f4f8ed; }
QPushButton#weight:hover { background-color:#e1efc9; }
QPushButton#weight:disabled { color:#858d7e; background-color:#fafbf8; }
QDoubleSpinBox { padding:5px 3px; }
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
        self.host = parent
        self.setObjectName('LXDragWeightsDock')
        self.setAllowedAreas(Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowIcon(QIcon(str(ROOT / '.lxtool/icon.png')))
        self.setMinimumWidth(378)
        self.setStyleSheet(STYLE + STYLE_EXTRA)
        self.session = self.handle = self.display = None
        self.busy = self.refresh_needed = False
        self.last_poll = self.last_stats = 0.
        self.last_selection = None
        self.picker = None
        self.axis_action = None
        self.saved_axis = None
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
        layout.setSpacing(6)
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
        opts = row(layout)
        self.enabled_axes = QCheckBox('拖点轴')
        self.enabled_axes.setToolTip('拖点轴优先响应。按住 Ctrl、Shift 或 Alt 暂时让出视口。')
        self.enabled_axes.setChecked(True)
        self.enabled_axes.toggled.connect(lambda: self.run(self.rebuild_axes))
        opts.addWidget(self.enabled_axes)
        self.hide_max = QCheckBox('隐藏 Max 轴')
        self.hide_max.setToolTip('暂时隐藏 Max 原生变换轴，取消或关闭工具时恢复原显示设置。')
        self.hide_max.toggled.connect(lambda: self.run(self.apply_max_axis))
        opts.addWidget(self.hide_max)
        self.shading = QCheckBox('保持权重着色')
        self.shading.setChecked(True)
        self.shading.setToolTip('开启时保持 Skin 权重着色，关闭后恢复 Max 原有设置。')
        self.shading.toggled.connect(lambda: self.run(self.apply_shading))
        opts.addWidget(self.shading)
        self.cancel_button = self.button(opts, '还原本轮', self.cancel)
        self.cancel_button.setToolTip('还原从选中当前这组顶点以来的拖动。')
        self.cancel_button.setEnabled(False)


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
        values = row(layout)
        self.offsets = []
        for axis in 'XYZ':
            value = QDoubleSpinBox()
            value.setRange(-1e7, 1e7)
            value.setDecimals(3)
            value.setPrefix(axis+' ')
            value.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
            value.setMinimumWidth(0)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            values.addWidget(value, 1)
            self.offsets.append(value)
        self.nudge = self.button(values, '位移', self.offset)
        self.nudge.setEnabled(False)
        self.nudge.setToolTip('按当前坐标轴输入相对位移，回车后点击位移。')
        self.controls = {}
        def control(line, caption, name, action):
            button = self.button(line, caption, action)
            button.setObjectName('weight')
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setEnabled(False)
            self.controls[name] = button
        selects = row(layout)
        for caption, command in [('收缩','shrinkSelection'),('扩大','growSelection'),
                                 ('环','ringSelection'),('循环','loopSelection')]:
            control(selects,caption,command,lambda cmd=command:self.weight_command(cmd))
        snaps = row(layout)
        for caption in ['0','0.1','0.25','0.5','0.75','0.9','1']:
            control(snaps,caption,caption,lambda x=float(caption):self.weight_command('setWeight',x))
        def spinner(line, value, maximum, decimals=2):
            f = QDoubleSpinBox()
            f.setDecimals(decimals)
            f.setRange(0,maximum)
            f.setSingleStep(.05)
            f.setValue(value)
            f.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            f.setMinimumWidth(76)
            line.addWidget(f,1)
            return f
        self.factors = {}
        for caption, command, value, limit in [('设置权重','setWeight',.5,1.),('缩放权重','scaleWeight',.95,100.)]:
            line = row(layout)
            control(line,caption,command,lambda cmd=command:self.weight_command(cmd,self.factors[cmd].value()))
            self.factors[command] = spinner(line,value,limit)
            self.controls[command].setMinimumWidth(90)
            for name,step in [('+',.05),('−',-.05)]:
                op = 'addWeight' if command=='setWeight' else 'scaleWeight'
                amount = step if command=='setWeight' else 1.+step
                control(line,name,command+name,lambda cmd=op,x=amount:self.weight_command(cmd,x))
                self.controls[command+name].setMinimumWidth(44)
                self.controls[command+name].setToolTip(('增加' if step>0 else '减少')+(' 0.05' if command=='setWeight' else ' 5%'))
        clipboard = row(layout)
        for caption, command in [('复制','copyWeights'),('粘贴','pasteWeights'),('粘贴姿态','pasteWeightsByPos'),('混合','blendSelected')]:
            control(clipboard,caption,command,lambda cmd=command:self.weight_command(cmd))
        self.controls['pasteWeightsByPos'].setToolTip('按顶点位置与公差匹配 Max 权重工具的复制缓冲区。')
        blend = row(layout)
        blend.addWidget(label('粘贴姿态公差'))
        self.tolerance = spinner(blend,.1,1e6,3)
        control(blend,'平均选中权重','average',lambda:self.weight_command('average'))
        self.controls['average'].setMinimumWidth(114)
        self.controls['average'].setToolTip('把各影响的选区均值应用到每个选中点。保留锁定权重。')
        self.counters = label('复制缓冲区  0   ·   选中顶点  0','muted')
        layout.addWidget(self.counters)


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
        self.amount.setToolTip('添加时的初始权重。0% 也会在 Skin 保留影响。')
        add.addWidget(self.amount)
        self.add_button = self.button(add, '加入所选', self.add_bone)
        self.remove_button = self.button(add, '剔除选中', self.remove)
        edits = row(layout)
        self.plus_mode = self.button(edits, '添加骨骼', lambda: self.toggle_pick(False))
        self.minus_mode = self.button(edits, '减少骨骼', lambda: self.toggle_pick(True))
        self.clean_button = self.button(edits, '清除 0 影响骨骼', self.clean_zeros)
        self.clean_button.setToolTip('仅清除所选顶点上权重恰好为 0 的未锁定影响。保留 Skin 骨骼。')
        for button in (self.plus_mode, self.minus_mode):
            button.setCheckable(True)
            button.setStyleSheet('QPushButton:checked {background:#547932;color:white;font-weight:bold;}')
            button.setToolTip('暂时隐藏模型，在场景资源管理器或视口连续点选。再次点击结束。')
        self.remove_button.setToolTip('只从所选顶点移除，保留 Skin 骨骼。')
        self.edit_buttons = (self.plus_mode, self.minus_mode, self.clean_button, self.add_button, self.remove_button)
        for button in self.edit_buttons:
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
        self.saved_shading = None
        self.axes = Axes(self)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)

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
                self.abort_drag()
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
            if rt.modPanel.getCurrentObject() != skin:
                rt.execute('max modify mode')
                rt.modPanel.setCurrentObject(skin)
            skin.filter_vertices = True
            if rt.subObjectLevel != 1:
                rt.subObjectLevel = 1
        self.session = Session(obj, skin)
        self.apply_max_axis()
        self.apply_shading()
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

    def apply_max_axis(self, restore=False):
        if not restore and self.session and self.hide_max.isChecked():
            if self.axis_action is None:
                self.axis_action = rt.LXDragAxisAction()
            if self.axis_action is None:
                raise ValueError('当前 Max 没有可用的显示变换轴命令。')
            if self.saved_axis is None:
                self.saved_axis = bool(self.axis_action.isChecked)
            desired = False
        elif self.saved_axis is not None:
            desired, self.saved_axis = self.saved_axis, None
        else:
            return
        if bool(self.axis_action.isChecked) != desired:
            rt.execute('max showaxisicon')
            rt.setNeedsRedraw()

    def apply_shading(self):
        if not self.session:
            return
        skin = self.session.skin
        if self.shading.isChecked():
            if self.saved_shading is None:
                self.saved_shading = bool(skin.shadeweights)
            desired = True
        elif self.saved_shading is not None:
            desired, self.saved_shading = self.saved_shading, None
        else:
            return
        with pymxs.undo(False), pymxs.animate(False):
            if skin.shadeweights != desired:
                skin.shadeweights = desired
                rt.setNeedsRedraw()

    def count_selection(self):
        n = len(self.session.ids) if self.session else 0
        self.counters.setText(f'复制缓冲区  {_copied} 个顶点    ·    选中  {n} 个顶点')

    def read(self, selection=None):
        s = self.session
        if not s:
            return
        if selection is None:
            selection = tuple(int(i) for i in rt.skinOps.getSelectedVertices(s.skin))
        self.last_selection = selection
        self.clear_view()
        s.prepare(selection)
        self.count_selection()
        if not s.ids:
            self.summary.setText('等待选择顶点')
            self.message('直接在编辑封套中点选或框选，Ctrl 加选，Alt 减选。')
            return
        self.display = Display(s)
        single = len(s.ids) == 1
        self.options[0].setEnabled(single and bool(s.vertices))
        self.tree.headerItem().setText(1, '权重' if single else '首点权重')
        self.tree.headerItem().setText(2, '占比' if single else '选区均值')
        self.influence_title.setText('影响骨骼' if single else f'影响骨骼并集   ·   首点 #{s.ids[0]}')
        self.tree.blockSignals(True)
        try:
            for key in self.display.keys:
                name = str(s.bones[key].name) + ('  · 锁定' if key in s.locked else '')
                item = QTreeWidgetItem(self.tree, [name, '', ''])
                item.setToolTip(0, name)
                item.setData(0, Qt.ItemDataRole.UserRole, key)
                self.items[key] = item
        finally:
            self.tree.blockSignals(False)
        self.sync_bone()
        for name, button in self.controls.items():
            button.setEnabled(not (single and name in ('average','ringSelection','loopSelection')))
        self.add_button.setEnabled(True)
        self.plus_mode.setEnabled(True)
        self.minus_mode.setEnabled(True)
        self.clean_button.setEnabled(True)
        self.rebuild_axes()
        self.draw()
        if s.drag_error:
            self.message(s.drag_error, True)
        elif all(v.projection is None or v.projection.scale2 < 1e-16 for v in s.vertices.values()):
            self.message('当前姿势下可达位置重合。请弯曲关节、切到动作帧或添加影响。', True)
        else:
            self.message('拖动彩色轴、平面或中心圆点。松手后直接换点，右键取消拖动。')

    def current_selection(self):
        s = self.session
        if not s or rt.modPanel.getCurrentObject()!=s.skin or rt.subObjectLevel!=1:
            raise ValueError('请先进入 Skin 编辑封套。')
        selection = tuple(rt.skinOps.getSelectedVertices(s.skin))
        if selection != self.last_selection or self.refresh_needed:
            self.refresh_needed = False
            self.read(selection)
        if not selection:
            raise ValueError('请先选择 Skin 顶点。')
        return s

    def weight_command(self, command, *args):
        global _copied
        s = self.current_selection()
        if command in ('shrinkSelection','growSelection','loopSelection','ringSelection'):
            getattr(rt.skinOps, command)(s.skin)
        elif command == 'copyWeights':
            if rt.skinOps.copyWeights(s.skin) is False:
                raise ValueError('Skin 复制失败。')
            _copied = len(s.ids)
            self.count_selection()
            self.message(f'已复制 {_copied} 个顶点的权重。')
            return
        elif command == 'average':
            s.average()
        else:
            if command == 'pasteWeightsByPos':
                args = (self.tolerance.value(),)
            s.native(command, *args)
        self.read()
        if command == 'average':
            self.message('已按选区平均权重，可用 Ctrl+Z 撤销。')

    def clear_view(self):
        self.stop()
        rt.LXDragData = None
        rt.LXDragStopWatch()
        self.display = None
        self.items = {}
        self.tree.clear()
        for button in (*self.controls.values(), *self.edit_buttons):
            button.setEnabled(False)
        rt.setNeedsRedraw()

    def sync_bone(self):
        active = int(rt.skinOps.getSelectedBone(self.session.skin) or 0)
        item = self.items.get(active)
        if self.tree.currentItem() != item:
            self.tree.blockSignals(True)
            try:
                self.tree.setCurrentItem(item)
            finally:
                self.tree.blockSignals(False)
        self.remove_button.setEnabled(bool(item and active not in self.session.locked))

    def tree_choice(self, item, previous):
        key = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        self.remove_button.setEnabled(bool(key and self.session and key not in self.session.locked))
        if key and self.session and not self.busy:
            self.run(lambda: rt.skinOps.selectBone(self.session.skin, key))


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
        if self.display and not self.busy:
            self.run(self.rebuild_axes)

    def update_center(self):
        choice = str(rt.getCoordCenter())
        self.center_info.setText({'local': 'Max 轴点中心 · 各点独立朝向骨骼',
                                  'selection': 'Max 选择中心 · 共用选区朝向',
                                  'system': 'Max 变换坐标中心 · 共用移动轴'}.get(choice, choice))

    def edit(self, bone, remove=False):
        s = self.current_selection()
        self.stop()
        try:
            key = s.edit(bone, remove, self.amount.value() / 100.)
        except Exception:
            self.refresh_needed = True
            raise
        self.populate_bones()
        self.read()
        if key in self.items:
            rt.skinOps.selectBone(s.skin, key)
            self.sync_bone()
        self.message('已从选中点剔除影响。' if remove else '已加入选中点，可拖动调整。')

    def add_bone(self):
        index = self.pick.findText(self.pick.currentText())
        if index < 0:
            raise ValueError('请从搜索结果中选中一个骨骼。')
        self.edit(self.session.bones[self.pick.itemData(index)])

    def clean_zeros(self):
        count = self.current_selection().clean_zeros()
        self.read()
        self.message(f'已清除选中点的 {count} 个零权重影响。未移除 Skin 骨骼。')

    def pick_controls(self):
        pick = self.picker
        self.tree.setColumnHidden(2, bool(pick))
        for control in (self.bind_button, self.enabled_axes, self.shading, self.mode,
                        self.direction, self.pick, self.tree):
            control.setEnabled(not pick)
        for mode, button, text in ((False, self.plus_mode, '添加'), (True, self.minus_mode, '减少')):
            active = bool(pick and mode == pick.remove)
            button.setText(('结束' + text) if active else (text + '骨骼'))
            button.setChecked(active)
            button.setEnabled(bool(self.session and self.session.ids))
        if pick:
            verb = '减少' if pick.remove else '添加'
            self.influence_title.setText('本轮拾取记录')
            self.tree.headerItem().setText(1, '操作')
            self.tree.headerItem().setText(2, '')
            self.summary.setText(f'{verb}模式   ·   已保留 {len(pick.ids)} 个选中点')
            self.message(f'在层级目录或视口点选骨骼，点击「结束{verb}」回到编辑封套。')

    def toggle_pick(self, remove):
        try:
            if self.picker:
                if self.picker.remove == remove:
                    self.finish_pick()
                else:
                    self.picker.remove = remove
                return
            s = self.current_selection()
            s.check()
            picker = BonePicker(s, remove)
            self.clear_view()
            self.picker = picker
            try:
                picker.start()
            except Exception:
                self.finish_pick()
                raise
        finally:
            self.pick_controls()

    def finish_pick(self, refresh=True):
        picker, self.picker = self.picker, None
        if not picker:
            return
        try:
            picker.finish()
        finally:
            self.pick_controls()
        if refresh:
            self.refresh_needed = False
            self.session = Session(picker.obj, picker.skin)
            self.populate_bones()
            self.apply_shading()
            self.read()

    def poll_pick(self):
        if self.refresh_needed or not rt.isValidNode(self.picker.obj):
            self.finish_pick()
            return
        nodes = list(rt.selection)
        if not nodes:
            return
        picker = self.picker
        verb = '减少' if picker.remove else '添加'
        try:
            for node in nodes:
                picker.apply(node, self.amount.value() / 100.)
                item = QTreeWidgetItem(self.tree, [str(node.name), verb, ''])
                self.tree.scrollToItem(item)
        except Exception:
            if list(rt.selection) or not rt.isValidNode(picker.obj) or not picker.obj.isNodeHidden:
                self.finish_pick()
            raise
        self.message(f'已{verb} {nodes[-1].name}。继续点选，或点击「结束{verb}」。')

    def remove(self):
        item = self.tree.currentItem()
        if item:
            self.edit(self.session.bones[item.data(0, Qt.ItemDataRole.UserRole)], True)

    def rebuild_axes(self):
        self.stop()
        s = self.session
        if not s or not self.enabled_axes.isChecked() or not s.vertices:
            return
        self.handle = MoveHandle(s, self.mode.currentData(), self.direction_node())
        self.nudge.setEnabled(True)
        self.axes.sync()

    def begin_drag(self, axis, xy):
        h = self.handle
        s = self.current_selection()
        if not h or h is not self.handle or rt.LXDragPoseDirty:
            return
        h.align(self.mode.currentData(), self.direction_node())
        h.press(axis, xy)
        self.axes.pressed = True
        self.axes.hot = axis
        self.axes.update()

    def drag(self, xy, final):
        if not self.handle or not self.axes.pressed:
            return
        if rt.LXDragPoseDirty or self.axes.hwnd != int(rt.viewport.getHWnd()):
            self.abort_drag()
            return
        moved = self.handle.move(xy, final)
        if final:
            self.axes.pressed = False
            self.finish_drag()
        elif moved:
            self.axes.follow()
            self.draw()
            rt.redrawViews()

    def finish_drag(self):
        if self.session.active:
            self.session.finish()
            self.cancel_button.setEnabled(True)
        self.handle.align(self.mode.currentData(),self.direction_node())
        self.draw()
        self.axes.sync()

    def offset(self):
        s = self.current_selection()
        if not self.handle:
            return
        self.handle.align(self.mode.currentData(),self.direction_node())
        delta = blend(self.handle.frame, (f.value() for f in self.offsets))
        s.preview(self.handle.deltas(delta))
        self.finish_drag()
        for f in self.offsets:
            f.setValue(0.)

    def abort_drag(self):
        self.axes.pressed = False
        if self.session and self.session.active:
            self.session.cancel()
            self.draw()
            if self.handle:
                self.axes.sync()

    def cancel(self):
        self.abort_drag()
        if self.handle:
            self.session.commit(self.handle.initial, 'LX 还原本轮拖动')
            self.read()
            self.message('已还原本轮拖动。')

    def stop(self):
        self.axes.hide()
        self.cancel_button.setEnabled(False)
        self.nudge.setEnabled(False)
        self.handle = None
        self.abort_drag()

    def reset_model(self, restore=True):
        self.apply_max_axis(restore=True)
        self.finish_pick(refresh=False)
        self.stop()
        if self.original:
            obj, skin, level, vertex_filter = self.original
            self.original = None
            if rt.isValidNode(obj) and skin in list(obj.modifiers):
                with pymxs.undo(False), pymxs.animate(False):
                    if self.saved_shading is not None:
                        skin.shadeweights = self.saved_shading
                    skin.filter_vertices = vertex_filter
                    if restore and rt.modPanel.getCurrentObject() == skin and level is not None:
                        rt.subObjectLevel = level
        self.saved_shading = None
        self.session = None
        self.last_selection = None
        self.clear_view()
        self.count_selection()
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
            first = s.current[s.ids[0]].get(key, 0.)
            item.setText(1, f'{first:.2%}')
            item.setToolTip(2, f'选区平均权重 {w:.3%}')
            item.setData(2, Qt.ItemDataRole.UserRole, w)
        mode = f'单点  #{s.ids[0]}' if len(s.ids) == 1 else f'多点  {len(s.ids)} 个'
        count = len(totals)
        self.summary.setText(f'{mode}    ·    {count} 根影响骨骼    ·    {len(s.clamped)} 个到达边界')

    def tick(self):
        if self.busy or self.session is None:
            return
        self.run(self.poll)

    def poll(self):
        s = self.session
        if self.axes.pressed:
            if (not rt.isValidNode(s.obj) or rt.modPanel.getCurrentObject() != s.skin or
                    self.refresh_needed or rt.subObjectLevel != 1):
                self.abort_drag()
            return
        if rt.theHold.Holding() or rt.mouse.buttonStates[0]:
            return
        if self.picker:
            self.poll_pick()
            return
        if (not rt.isValidNode(s.obj) or rt.modPanel.getCurrentObject() != s.skin
                or rt.subObjectLevel != 1 or list(rt.selection) != [s.obj]):
            self.reset_model(restore=False)
            return
        if self.shading.isChecked() and not s.skin.shadeweights:
            self.apply_shading()
        if self.refresh_needed:
            self.refresh_needed = False
            self.session = Session(s.obj, s.skin)
            self.populate_bones()
            self.read()
            return
        ids = tuple(rt.skinOps.getSelectedVertices(s.skin))
        if ids != self.last_selection or (self.display and (rt.LXDragPoseDirty or str(rt.currentTime) != s.frame)):
            self.read(ids)
        elif self.handle:
            self.axes.sync()
        now = time.monotonic()
        if self.display and now - self.last_poll > .15:
            self.last_poll = now
            self.sync_bone()
            if self.center_info.isVisible():
                self.update_center()
            if self.handle and self.mode.currentData()=='max':
                self.handle.align('max',None)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.picker:
            self.run(self.finish_pick)
            event.accept()
        elif event.key() == Qt.Key.Key_Escape and self.axes.pressed:
            self.run(self.abort_drag)
            event.accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        global _window
        self.timer.stop()
        try:
            self.reset_model()
        finally:
            rt.callbacks.removeScripts(id=rt.Name('LXDragMapping'))
            rt.LXDragStopWatch()
            rt.unregisterRedrawViewsCallback(rt.LXDragDraw)
            rt.redrawViews()
            _window = None
            super().closeEvent(event)


def scene_event(event):
    if not _window:
        return
    if event in ('sceneUndo', 'sceneRedo'):
        # Skin owns the restore record. Do not run any UI or SkinOps in the hold.
        _window.refresh_needed = True
    elif event == 'filePreSave':
        _window.finish_pick()
        _window.abort_drag()
    else:
        _window.close()


def show():
    global _window
    if _window and isValid(_window):
        _window.show()
        _window.raise_()
        return
    rt.fileIn(str(ROOT / 'drag_weights/viewport.ms'), quiet=True)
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
    _window.resize(424, min(910, max(360, bounds.height() - 72)))
    frame = main.frameGeometry()
    x = min(bounds.right() - _window.width() - 12, frame.right() - _window.width() - 40)
    y = min(bounds.bottom() - _window.height() - 12, frame.top() + 100)
    _window.move(max(bounds.left(), x), max(bounds.top() + 32, y))
    _window.show()
    _window.raise_()
    if len(rt.selection) == 1 and any(rt.classOf(m) == rt.Skin for m in rt.selection[0].modifiers):
        _window.run(_window.bind)
