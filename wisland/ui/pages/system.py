# -*- coding: utf-8 -*-
"""总控制栏（声音 + 播放设备 / 亮度 / WLAN / 蓝牙 / 输入法 / 性能模式 / Clash Verge）、窗口切换、性能监控。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import run_bg
from ...services.control import POWER_MODES
from ...services.honor_perf import HONOR_LABEL, HONOR_MODES
from ..anim import clamp
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, ScrollArea, Segmented, Slider, Sparkline,
                       Themed, Tile, fmt_bytes, hbox, painter, vbox)
from .base import Page

Qt = QtCore.Qt
MODES = [("rule", "规则"), ("global", "全局"), ("direct", "直连")]
POWER_LABEL = {key: label for key, label, _ in POWER_MODES}


def short_node(name: str) -> str:
    """"JMS-1411881@c51s2.xxx:443" -> "c51s2"（@ 后面 5 个字符）。"""
    if "@" in name:
        return name.split("@", 1)[1][:5]
    return name


def _close_on_outside_click(m: QtWidgets.QMenu):
    """灵动岛不抢焦点，Qt 的"点外面关闭菜单"不会触发；这里轮询鼠标键，点到菜单外就关闭。"""
    import ctypes
    u32 = ctypes.WinDLL("user32")
    st = {"armed": False}
    t = QtCore.QTimer(m)
    t.setInterval(25)

    def down() -> bool:
        return any(u32.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02, 0x04))

    def tick():
        if not m.isVisible():
            t.stop()
            return
        if not st["armed"]:
            st["armed"] = not down()          # 先等打开菜单的那次按键松开
            return
        if down():
            pos = QtGui.QCursor.pos()
            menus = [w for w in QtWidgets.QApplication.topLevelWidgets()
                     if isinstance(w, QtWidgets.QMenu) and w.isVisible()]
            if not any(w.geometry().contains(pos) for w in menus):
                m.close()
                t.stop()
    t.timeout.connect(tick)
    m.aboutToShow.connect(lambda: (st.update(armed=False), t.start()))
    m.aboutToHide.connect(t.stop)


def styled_menu(parent=None) -> QtWidgets.QMenu:
    m = QtWidgets.QMenu(parent)
    _close_on_outside_click(m)
    m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    m.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    m.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
    bg, fg, sel = theme.menu_qss()
    m.setStyleSheet(
        f"QMenu{{background:{bg};border-radius:14px;padding:6px;color:{fg};font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}}"
        f"QMenu::item{{padding:6px 22px 6px 14px;border-radius:9px}}"
        f"QMenu::item:selected{{background:{sel}}}"
        f"QMenu::item:disabled{{color:gray}}"
        "QMenu::separator{height:6px;background:transparent}"
        "QMenu::indicator{width:0}")
    return m


class ControlsPage(Page):
    """总控制栏：声音（音量 + 播放设备）/ 亮度 / 快捷开关（WLAN、蓝牙、输入法、性能模式、Clash）。"""
    key, glyph, title, height = "ctl", G.SLIDERS, "控制", 204

    def __init__(self, ctx):
        super().__init__(ctx)
        # ---------------- 声音 ----------------
        self.vol = Slider(G.VOLUME)
        self.vol.moved.connect(self._set_vol)
        self.vol.icon_clicked.connect(lambda: ctx.audio.toggle_mute())
        self.out_label = Label("输出", 11.5, level=2)
        self.out_btn = PillButton("未找到播放设备", G.VOLUME, height=30)
        self.out_btn.setMaximumWidth(360)
        self.out_btn.setToolTip("选择声音播放设备")
        self.out_btn.clicked.connect(self._output_menu)
        self.out_gear = IconButton(G.GEAR, 28, 12, "打开声音设置")
        self.out_gear.clicked.connect(lambda: self._open_settings("ms-settings:sound"))
        self.sound_card = Card(radius=18)
        self.sound_card.setLayout(vbox(self.vol,
                                       hbox(self.out_label, self.out_btn, None, self.out_gear, spacing=8),
                                       spacing=6, margins=(12, 8, 10, 8)))
        # ---------------- 亮度 ----------------
        self.bri = Slider(G.SUN)
        self.bri.moved.connect(lambda v: ctx.brightness.set(None, round(v * 100)))
        self.bri_card = Card(radius=18)
        self.bri_card.setLayout(vbox(self.bri, spacing=0, margins=(12, 8, 12, 8)))
        # ---------------- 快捷开关 ----------------
        self.wifi = Tile(G.WIFI, "WLAN")
        self.bt = Tile(G.BT, "蓝牙")
        self.ime_tile = Tile(G.KEYBOARD, "输入法")
        self.perf = Tile(G.SPEED, "性能模式")
        self.proxy = Tile(G.GLOBE, "系统代理")
        self.tun = Tile(G.BOLT, "TUN 模式")
        self._tiles = [self.wifi, self.bt, self.ime_tile, self.perf, self.proxy, self.tun]
        self.wifi.clicked.connect(self._wifi_menu)
        self.bt.clicked.connect(self._bt_menu)
        self.ime_tile.clicked.connect(self._ime_menu)
        self.perf.clicked.connect(self._power_menu)
        self.proxy.clicked.connect(lambda: ctx.clash.set_sysproxy(not self._clash.get("sysproxy")))
        self.tun.clicked.connect(lambda: ctx.clash.set_tun(not self._clash.get("tun")))
        self.grid = QtWidgets.QGridLayout()
        self.grid.setSpacing(8)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.tiles_box = QtWidgets.QWidget()
        self.tiles_box.setLayout(self.grid)
        self._rows = 1

        # ---------------- Clash 卡片（仅在 Clash Verge 运行时出现） ----------------
        self.card = Card(radius=18)
        self.mode = Segmented([n for _, n in MODES])
        self.mode.setFixedWidth(168)
        self.mode.changed.connect(lambda i: ctx.clash.set_mode(MODES[i][0]))
        self.node = PillButton("节点", G.GLOBE, height=28)
        self.node.clicked.connect(self._node_menu)
        self.node.setMaximumWidth(190)
        self.speed = Label("", 11.5, level=2, num=True)
        self.clash_state = Label("Clash Verge", 13, W.DemiBold)
        openv = IconButton(G.OPEN, 28, 12, "打开 Clash Verge")
        openv.clicked.connect(lambda: ctx.clash.open_app())
        self.card.setLayout(vbox(hbox(self.clash_state, None, self.speed, openv, spacing=6),
                                 hbox(self.mode, None, self.node, spacing=8), spacing=6, margins=(14, 10, 10, 10)))

        self._radio = {}
        self._clash = {"ok": False}
        self._ime = {}
        self._ime_busy = False
        self._power = {}
        self._honor = {}
        # WLAN / 蓝牙设备面板状态
        self._wifi_menu_ref = None
        self._wifi_scan_seq = 0
        self._wifi_scanning = False
        self._bt_menu_ref = None
        self._bt_seq = 0
        self._bt_job = None          # {"name","addr","what":"connect"|"disconnect"}
        self.setLayout(vbox(self.sound_card, self.bri_card, self.tiles_box, self.card, spacing=8))
        for w in (self.card, self.proxy, self.tun):
            w.hide()
        self._relayout_tiles()
        self._fit_height()
        self.poll = QtCore.QTimer(self)
        self.poll.setInterval(1500)
        self.poll.timeout.connect(self._poll)

    # ---------------- 布局 / 高度 ----------------
    def _relayout_tiles(self):
        """无 Clash：4 个磁贴一行；有 Clash：6 个磁贴 3 列 2 行。"""
        while self.grid.count():
            self.grid.takeAt(0)
        clash_ok = bool(self._clash.get("ok"))
        tiles = self._tiles if clash_ok else self._tiles[:4]
        cols = 3 if clash_ok else 4
        for k in range(6):
            self.grid.setColumnStretch(k, 0)
            self.grid.setRowStretch(k, 0)
        for i, t in enumerate(tiles):
            self.grid.addWidget(t, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)
        self._rows = (len(tiles) + cols - 1) // cols

    def _fit_height(self):
        rows = max(1, self._rows)
        h = 86 + 8 + 50 + 8 + (52 * rows + 8 * (rows - 1))
        if self._clash.get("ok"):
            h += 8 + 82
        self.set_height(h)

    # ---------------- 动作 ----------------
    def _open_settings(self, uri: str):
        import os
        try:
            os.startfile(uri)  # noqa: S606
        except OSError:
            pass
        if self.island:
            self.island.collapse()

    def _toggle(self, kind: str):
        """可用就切换开关；检测不到（台式机没蓝牙 / 驱动不支持）时打开对应的系统设置页。"""
        if not self._radio.get(f"{kind}_available", False):
            self._open_settings("ms-settings:" + ("bluetooth" if kind == "bt" else "network-wifi"))
            return
        if kind == "bt":
            self.ctx.radio.set_bluetooth(not self._radio.get("bt_on"))
        else:
            self.ctx.radio.set_wifi(not self._radio.get("wifi_on"))

    # ---------------- WLAN 设备面板 ----------------
    def _wifi_menu(self):
        """点 WLAN 磁贴：弹出附近网络列表（信号 / 加密 / 已连接），点一下切换连接。"""
        d = self._radio or {}
        if not d.get("wifi_available", True) and not d.get("wifi_on"):
            self._open_settings("ms-settings:network-wifi")
            return
        radio = self.ctx.radio
        m = self._menu()
        self._wifi_menu_ref = m
        cache = list(getattr(radio, "wifi_cache", []) or [])
        self._fill_wifi_menu(m, cache, scanning=bool(d.get("wifi_on") and not cache))
        self._popup(m)
        if d.get("wifi_on"):
            self._wifi_start_scan(m)

    def _wifi_start_scan(self, m: QtWidgets.QMenu):
        if not self._radio.get("wifi_on"):
            return
        radio = self.ctx.radio
        self._wifi_scan_seq += 1
        seq = self._wifi_scan_seq
        self._wifi_scanning = True

        def done(nets):
            if seq != self._wifi_scan_seq:
                return
            self._wifi_scanning = False
            if m is self._wifi_menu_ref and m.isVisible():
                self._fill_wifi_menu(m, nets or [], scanning=False)

        def err(_e):
            if seq == self._wifi_scan_seq:
                self._wifi_scanning = False

        run_bg(radio.wifi_scan, on_done=done, on_error=err)

    def _fill_wifi_menu(self, m: QtWidgets.QMenu, nets: list, scanning: bool = False):
        m.clear()
        d = self._radio or {}
        on = bool(d.get("wifi_on"))
        cur = d.get("wifi_ssid") or ""
        sig = d.get("wifi_signal")
        if not on:
            head = "WLAN · 已关闭"
        elif cur:
            head = f"WLAN · 已连接 {cur}" + (f" · {sig}%" if sig else "")
        else:
            head = "WLAN · 已开启 · 未连接"
        a = m.addAction(head)
        a.setEnabled(False)
        if not on:
            if d.get("wifi_available", True):
                a = m.addAction("    开启 WLAN")
                a.triggered.connect(lambda: self.ctx.radio.set_wifi(True))
            else:
                a = m.addAction("    未检测到无线网卡")
                a.setEnabled(False)
            m.addSeparator()
            a = m.addAction("    WLAN 设置…")
            a.triggered.connect(lambda: self._open_settings("ms-settings:network-wifi"))
            return
        if cur:
            a = m.addAction("    断开连接")
            a.triggered.connect(self._wifi_disconnect)
        a = m.addAction("    重新扫描")
        a.triggered.connect(lambda: self._wifi_start_scan(m))
        a = m.addAction("    关闭 WLAN")
        a.triggered.connect(lambda: self.ctx.radio.set_wifi(False))
        m.addSeparator()
        if scanning and not nets:
            a = m.addAction("    正在扫描…")
            a.setEnabled(False)
        for net in nets[:12]:
            ssid = net.get("ssid") or ""
            mark = "✓  " if net.get("connected") else "    "
            tail = f"{int(net.get('signal') or 0):>3d}%  {net.get('security') or ''}"
            a = m.addAction(f"{mark}{ssid}    {tail}")
            a.triggered.connect(lambda _=False, n=dict(net): self._wifi_click(n))
        if nets and self._wifi_scanning:
            a = m.addAction("    正在刷新…")
            a.setEnabled(False)
        m.addSeparator()
        a = m.addAction("    WLAN 设置…")
        a.triggered.connect(lambda: self._open_settings("ms-settings:network-wifi"))

    def _wifi_click(self, net: dict):
        if net.get("connected"):
            self._wifi_disconnect()
        elif net.get("secure"):
            self._wifi_ask_password(net)
        else:
            self._wifi_join(net.get("ssid") or "", None)

    def _wifi_ask_password(self, net: dict):
        ssid = net.get("ssid") or ""
        pw, ok = QtWidgets.QInputDialog.getText(
            None, "连接 WLAN", f"输入「{ssid}」的密码（{net.get('security') or '加密'}）",
            QtWidgets.QLineEdit.EchoMode.Password)
        if ok and pw:
            self._wifi_join(ssid, pw)

    def _wifi_join(self, ssid: str, password: str | None):
        radio = self.ctx.radio
        if self.island:
            self.island.activity({"glyph": G.WIFI, "title": f"正在连接 {ssid}…"}, 6.0)

        def done(res):
            res = res or {}
            if not res.get("ok") and self.island:
                self.island.activity({"glyph": G.WIFI, "title": f"{ssid} 连接失败",
                                      "sub": res.get("err") or ""}, 4.0)

        run_bg(lambda: radio.wifi_connect(ssid, password), on_done=done)

    def _wifi_disconnect(self):
        run_bg(self.ctx.radio.wifi_disconnect)

    # ---------------- 蓝牙设备面板 ----------------
    def _bt_menu(self):
        """点蓝牙磁贴：弹出已配对设备（已连接置顶），点一下连接 / 断开。"""
        d = self._radio or {}
        if not d.get("bt_available", True) and not d.get("bt_on"):
            self._open_settings("ms-settings:bluetooth")
            return
        radio = self.ctx.radio
        m = self._menu()
        self._bt_menu_ref = m
        self._fill_bt_menu(m)
        self._popup(m)
        if d.get("bt_on"):
            self._bt_refresh(m)

    def _bt_refresh(self, m: QtWidgets.QMenu):
        radio = self.ctx.radio
        self._bt_seq += 1
        seq = self._bt_seq

        def done(_devs):
            if seq == self._bt_seq and m is self._bt_menu_ref and m.isVisible():
                self._fill_bt_menu(m)

        run_bg(radio.bt_scan, on_done=done, on_error=lambda _e: None)

    def _fill_bt_menu(self, m: QtWidgets.QMenu):
        m.clear()
        d = self._radio or {}
        on = bool(d.get("bt_on"))
        conn = d.get("bt_connected") or []
        if not on:
            head = "蓝牙 · 已关闭"
        elif conn:
            head = "蓝牙 · 已连接 " + "、".join(conn[:2])
        else:
            head = "蓝牙 · 已开启 · 未连接设备"
        a = m.addAction(head)
        a.setEnabled(False)
        if not on:
            if d.get("bt_available", True):
                a = m.addAction("    开启蓝牙")
                a.triggered.connect(lambda: self.ctx.radio.set_bluetooth(True))
            else:
                a = m.addAction("    未检测到蓝牙")
                a.setEnabled(False)
            m.addSeparator()
            a = m.addAction("    蓝牙设置…")
            a.triggered.connect(lambda: self._open_settings("ms-settings:bluetooth"))
            return
        job = self._bt_job
        if job:
            a = m.addAction(f"    {'正在连接' if job.get('what') == 'connect' else '正在断开'} {job.get('name')}…")
            a.setEnabled(False)
            m.addSeparator()
        devs = list(getattr(self.ctx.radio, "bt_cache", []) or [])
        if not devs:
            a = m.addAction("    正在查找设备…")
            a.setEnabled(False)
        for dev in devs[:12]:
            name = dev.get("name") or ""
            connected = bool(dev.get("connected"))
            mark = "✓  " if connected else "    "
            tail = "已连接 · 点击断开" if connected else "点击连接"
            a = m.addAction(f"{mark}{name}    {tail}")
            a.triggered.connect(lambda _=False, dv=dict(dev): self._bt_click(dv))
        a = m.addAction("    关闭蓝牙")
        a.triggered.connect(lambda: self.ctx.radio.set_bluetooth(False))
        m.addSeparator()
        a = m.addAction("    刷新设备列表")
        a.triggered.connect(lambda: self._bt_refresh(m))
        a = m.addAction("    蓝牙设置…")
        a.triggered.connect(lambda: self._open_settings("ms-settings:bluetooth"))

    def _bt_click(self, dev: dict):
        if self._bt_job is not None:
            return
        name, addr, connected = dev.get("name") or "", dev.get("addr") or "", bool(dev.get("connected"))
        if not addr:
            return
        self._bt_job = {"name": name, "addr": addr, "what": "disconnect" if connected else "connect"}
        radio = self.ctx.radio
        if self.island:
            self.island.activity({"glyph": G.BT, "title": (f"正在断开 {name}…" if connected else f"正在连接 {name}…")},
                                 20.0)
        fn = radio.bt_disconnect if connected else radio.bt_connect

        def done(res):
            self._bt_job = None
            res = res or {}
            if not res.get("ok") and self.island:
                self.island.activity({"glyph": G.BT, "title": f"{name} {'断开' if connected else '连接'}失败",
                                      "sub": res.get("err") or ""}, 4.0)

        def err(e):
            self._bt_job = None
            if self.island:
                self.island.activity({"glyph": G.BT, "title": f"{name} 操作失败", "sub": str(e)}, 4.0)

        run_bg(lambda: fn(addr), on_done=done, on_error=err)

    def _set_vol(self, v: float):
        a = self.ctx.audio
        a.set_volume(v)
        if v > 0.001 and a.muted():
            a.set_muted(False)          # 调大音量时顺便取消静音（否则看起来"没反应"）

    # ---------------- 数据 ----------------
    def set_volume(self, v: float, muted: bool):
        self.vol.glyph = G.MUTE if muted else (G.VOLUME_LOW if v < 0.34 else G.VOLUME)
        self.vol.label = "静音" if muted else ""
        self.vol.set_value(v)

    def set_brightness(self, mons: list):
        if not mons:
            self.bri.label = "不支持"
            self.bri.update()
            return
        vals = [m.get("brightness") for m in mons if m.get("brightness") is not None]
        if vals:
            self.bri.label = ""
            self.bri.set_value(sum(vals) / len(vals) / 100)

    def set_radio(self, d: dict):
        self._radio = d
        self.wifi.set_state(bool(d.get("wifi_on")),
                            (d.get("wifi_ssid") or ("已开启" if d.get("wifi_on") else "已关闭"))
                            + (f" · {d['wifi_signal']}%" if d.get("wifi_signal") and d.get("wifi_ssid") else ""),
                            d.get("wifi_available", True))
        bt_ok = d.get("bt_available", True)
        conn = d.get("bt_connected") or []
        if not bt_ok:
            sub = "未检测到 · 点击打开设置"
        elif not d.get("bt_on"):
            sub = "已关闭"
        elif conn:
            sub = "已连接 " + conn[0] + (f" 等 {len(conn)} 台" if len(conn) > 1 else "")
        else:
            sub = "已开启 · 点击选择设备"
        self.bt.set_state(bool(d.get("bt_on")), sub, bt_ok)
        # 面板正开着时同步刷新（比如后台刚连上 / 断开了设备）
        wm = self._wifi_menu_ref
        if wm is not None and wm.isVisible():
            self._fill_wifi_menu(wm, list(getattr(self.ctx.radio, "wifi_cache", []) or []), scanning=self._wifi_scanning)
        bm = self._bt_menu_ref
        if bm is not None and bm.isVisible():
            self._fill_bt_menu(bm)

    def set_output(self, d: dict):
        """当前默认播放设备：{id, name}。"""
        name = (d or {}).get("name") or ""
        self.out_btn.set_text(name or "未找到播放设备")

    def set_ime(self, d: dict):
        self._ime = d or {}
        chinese = bool(d.get("chinese"))
        zh = bool(d.get("zh"))
        name = d.get("name") or ""
        if chinese:
            sub = ("中" if zh else "英") + (f" · {name}" if name else "")
            self.ime_tile.set_state(zh, sub)
        else:
            self.ime_tile.set_state(False, (f"英 · {name}" if name else "英文键盘"))

    def set_power(self, d: dict):
        self._power = d or {}
        self._refresh_perf_tile()

    def set_honor(self, d: dict):
        """荣耀电脑管家性能模式：{supported, elevated, ok, mode, error}，mode 0=智能 1=高能。"""
        self._honor = d or {}
        self._refresh_perf_tile()

    def _refresh_perf_tile(self):
        """性能模式磁贴：荣耀性能模式可用时优先显示「智能 / 高能」，否则显示 Windows 电源模式。"""
        d = self._power or {}
        h = self._honor or {}
        pct = d.get("percent")
        if h.get("supported") and h.get("ok"):
            mode = h.get("mode")
            label = HONOR_LABEL.get(mode, f"模式 {mode}")
            sub = label + (f" · {pct}%" if pct is not None else "")
            self.perf.set_state(mode == 1, sub, True)
            return
        mode = d.get("mode", "unknown")
        supported = bool(d.get("supported"))
        label = POWER_LABEL.get(mode, "自定义" if supported else "不可用")
        sub = label + (f" · {pct}%" if pct is not None else "")
        self.perf.set_state(supported and mode != "balanced" and mode != "unknown", sub, supported)

    def set_clash(self, d: dict):
        was = bool(self._clash.get("ok"))
        self._clash = d
        ok = bool(d.get("ok"))
        # 只有检测到 Clash Verge 在运行时才显示代理相关的卡片和磁贴（没装的用户看不到无用的面板）
        for w in (self.card, self.proxy, self.tun):
            w.setVisible(ok)
        self.proxy.set_state(bool(d.get("sysproxy")), "127.0.0.1" if d.get("sysproxy") else "已关闭")
        self.tun.set_state(bool(d.get("tun")), "已开启" if d.get("tun") else "已关闭", bool(ok))
        if ok:
            self.clash_state.setText("Clash Verge")
            self.speed.setText(f"↑ {fmt_bytes(d.get('up', 0), True)}   ↓ {fmt_bytes(d.get('down', 0), True)}")
            keys = [k for k, _ in MODES]
            if d.get("mode") in keys:
                self.mode.set_index(keys.index(d["mode"]))
            delay = d.get("delay")
            node = short_node(d.get("node") or "—")
            self.node.set_text(f"{node}" + (f"  {delay}ms" if delay else ""))
        else:
            self.clash_state.setText("Clash 未运行")
            self.speed.setText(d.get("error") or "")
            self.node.set_text("—")
        if ok != was:
            self._relayout_tiles()
            self._fit_height()

    # ---------------- 菜单 ----------------
    def _menu(self) -> QtWidgets.QMenu:
        m = styled_menu(self)
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        return m

    def _popup(self, m: QtWidgets.QMenu):
        m.popup(QtGui.QCursor.pos())

    def _output_menu(self):
        audio = self.ctx.audio
        devs = audio.output_devices()            # 缓存，秒开；同时后台刷新，下次打开就是最新的
        audio.refresh_outputs()
        m = self._menu()
        if not devs:
            a = m.addAction("没有可用的播放设备")
            a.setEnabled(False)
        for d in devs[:12]:
            a = m.addAction(("✓  " if d.get("default") else "    ") + d["name"])
            a.triggered.connect(lambda _=False, dev_id=d["id"]: self._select_output(dev_id))
        m.addSeparator()
        a = m.addAction("    声音设置…")
        a.triggered.connect(lambda: self._open_settings("ms-settings:sound"))
        self._popup(m)

    def _select_output(self, dev_id: str):
        if not self.ctx.audio.set_output_device(dev_id):     # 成功后由 output_changed 刷新按钮
            self.out_btn.set_text("切换失败 · 点击重试")

    def _ime_menu(self):
        d = self._ime or {}
        ime = getattr(self.ctx, "ime", None)
        if ime is None:
            return
        m = self._menu()
        cur = ("中文" if d.get("zh") else "英文") if d.get("chinese") else "英文键盘"
        head = m.addAction(f"当前：{cur}" + (f" · {d['name']}" if d.get("name") else ""))
        head.setEnabled(False)
        if d.get("chinese"):
            a = m.addAction("    切换 中 / 英  (Shift)")
            a.triggered.connect(lambda: ime.toggle_zh())
        layouts = ime.installed_layouts()
        if layouts:
            m.addSeparator()
            for it in layouts[:10]:
                a = m.addAction(("✓  " if it["klid"] == d.get("klid") else "    ") + it["name"])
                a.triggered.connect(lambda _=False, k=it["klid"]: ime.set_layout(k))
        m.addSeparator()
        a = m.addAction("    语言和输入法设置…")
        a.triggered.connect(lambda: self._open_settings("ms-settings:keyboard"))
        self._popup(m)

    def _power_menu(self):
        d = self._power or {}
        h = self._honor or {}
        honor_ok = bool(h.get("supported"))
        if not d.get("supported") and not honor_ok:
            self._open_settings("ms-settings:powersleep")
            return
        m = self._menu()
        bits = []
        if d.get("plugged") is not None:
            bits.append("已接通电源" if d.get("plugged") else "使用电池")
        if d.get("percent") is not None:
            bits.append(f"电量 {d['percent']}%")
        head = m.addAction("当前：" + (" · ".join(bits) if bits else "电源模式"))
        head.setEnabled(False)
        if honor_ok:
            svc = getattr(self.ctx, "honor", None)
            hmode = h.get("mode") if h.get("ok") else -1
            t = m.addAction("荣耀性能模式")
            t.setEnabled(False)
            for key, label, desc in HONOR_MODES:
                a = m.addAction(("✓  " if hmode == key else "    ") + f"{label}    {desc}")
                if svc is not None:
                    a.triggered.connect(lambda _=False, k=key: svc.set_mode(k))
            m.addSeparator()
            t2 = m.addAction("Windows 电源模式")
            t2.setEnabled(False)
        for key, label, desc in POWER_MODES:
            a = m.addAction(("✓  " if d.get("mode") == key else "    ") + f"{label}    {desc}")
            a.triggered.connect(lambda _=False, k=key: self.ctx.power.set_mode(k))
        m.addSeparator()
        a = m.addAction("    电源和电池设置…")
        a.triggered.connect(lambda: self._open_settings("ms-settings:powersleep"))
        self._popup(m)

    def _node_menu(self):
        d = self._clash
        nodes = d.get("nodes") or []
        if not nodes:
            return
        m = self._menu()
        group = d.get("group")
        for n in nodes[:60]:
            a = m.addAction(("✓  " if n == d.get("node") else "    ") + short_node(n) + ("" if "@" not in n else f"    {n.split('@')[0]}"))
            a.triggered.connect(lambda _=False, n=n: self.ctx.clash.select(group, n))
        m.addSeparator()
        t = m.addAction("    测试当前节点延迟")
        t.triggered.connect(lambda: self.ctx.clash.test_delay(d.get("node"), lambda ms: self.node.set_text(
            f"{short_node(d.get('node') or '')}  {ms}ms" if ms else f"{short_node(d.get('node') or '')}  超时")))
        self._popup(m)

    # ---------------- 显示期间轮询 ----------------
    def on_show(self):
        super().on_show()
        self.ctx.brightness.refresh()
        self.ctx.radio.refresh()
        try:
            info = self.ctx.audio.current_output()      # 用缓存秒开，枚举在后台线程（约 250ms 的阻塞已去掉）
            if info is not None:
                self.set_output(info)
            self.ctx.audio.refresh_outputs()
        except Exception:  # noqa: BLE001
            pass
        self._poll()
        self.poll.start()

    def on_hide(self):
        super().on_hide()
        self.poll.stop()

    def _poll(self):
        # 输入法状态要跨进程给 IME 窗口发同步消息（窗口忙时一次能卡几十毫秒），放后台线程刷新，
        # 结果由 ime.changed 信号回到主线程；性能模式读取很快，留在主线程。
        ime = getattr(self.ctx, "ime", None)
        if ime is not None and not self._ime_busy:
            self._ime_busy = True

            def _ime_done(_res=None):
                self._ime_busy = False

            def _ime_err(_exc=None):
                self._ime_busy = False

            run_bg(ime.refresh, on_done=_ime_done, on_error=_ime_err)
        power = getattr(self.ctx, "power", None)
        if power is not None:
            try:
                power.refresh()
            except Exception:  # noqa: BLE001
                pass


# ======================================================================== 窗口切换
class WinCard(Hoverable):
    closed = QtCore.Signal()

    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        img = info.get("icon")
        self.pm = QtGui.QPixmap.fromImage(img) if isinstance(img, QtGui.QImage) and not img.isNull() else None
        self.setFixedHeight(54)
        self.setToolTip(f"{info.get('title')}\n{info.get('exe')}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton or (
                e.button() == Qt.MouseButton.LeftButton and self._close_rect().contains(e.position())):
            self.closed.emit()
            return
        super().mouseReleaseEvent(e)

    def _close_rect(self):
        return QtCore.QRectF(self.width() - 26, 6, 20, 20)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.7 * self._hover.x) if not self.info.get("active") else theme.active_pill())
        p.drawRoundedRect(r, 14, 14)
        ir = QtCore.QRectF(r.x() + 10, r.center().y() - 14, 28, 28)
        if self.pm is not None:
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(icon_font(18))
            p.setPen(theme.text(0.8))
            p.drawText(ir, Qt.AlignmentFlag.AlignCenter, G.APPS)
        tx = ir.right() + 9
        tw = r.right() - tx - (26 if self._hover.x > 0.3 else 8)
        p.setFont(ui_font(12.5, W.Medium))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(tx, r.y() + 8, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.info.get("title", ""), Qt.TextElideMode.ElideRight, int(tw)))
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(tx, r.y() + 27, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                   (self.info.get("exe") or "").removesuffix(".exe"))
        if self._hover.x > 0.05:
            cr = self._close_rect()
            c = theme.text(0.55 * self._hover.x)
            p.setFont(icon_font(10))
            p.setPen(c)
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.CLOSE)


class TasksPage(Page):
    key, glyph, title, height = "tasks", G.WINDOWS, "窗口", 300

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sc = ScrollArea()
        self.grid = QtWidgets.QGridLayout(self.sc.inner)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setSpacing(8)
        self.count = Label("", 12, level=3)
        self.setLayout(vbox(hbox(Label("点击切换 · 中键或 × 关闭", 12, level=2), None, self.count), (self.sc, 1), spacing=8))
        self.timer = QtCore.QTimer(self, interval=2000, timeout=self.refresh)
        self._sig = None

    def refresh(self):
        wins = self.ctx.windows.list_windows()
        sig = tuple((w["hwnd"], w["title"], w.get("active")) for w in wins)
        if sig == self._sig:
            return
        self._sig = sig
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        cols = 3
        for i, w in enumerate(wins):
            c = WinCard(w)
            c.clicked.connect(lambda h=w["hwnd"]: self._activate(h))
            c.closed.connect(lambda h=w["hwnd"]: self._close(h))
            self.grid.addWidget(c, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)
        self.grid.setRowStretch(len(wins) // cols + 1, 1)
        self.count.setText(f"{len(wins)} 个窗口")
        rows = (len(wins) + cols - 1) // cols
        self.set_height(int(clamp(30 + rows * 62, 120, 330)))

    def _activate(self, hwnd):
        if self.island:
            self.island.collapse()
        QtCore.QTimer.singleShot(60, lambda: self.ctx.windows.activate(hwnd))

    def _close(self, hwnd):
        self.ctx.windows.close(hwnd)
        QtCore.QTimer.singleShot(400, self.refresh)

    def on_show(self):
        super().on_show()
        self._sig = None
        self.refresh()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()


# ======================================================================== 性能
class Meter(Card):
    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent, 18)
        self.t = Label(title, 12, W.DemiBold, level=2)
        self.v = Label("--", 22, W.DemiBold, num=True)
        self.v.setFixedHeight(30)
        self.sub = Label("", 10.5, level=3)
        self.spark = Sparkline(color=QtGui.QColor(color), fixed_max=100)
        self.spark.setFixedHeight(40)
        self.setLayout(vbox(hbox(self.t, None, self.sub), self.v, self.spark, spacing=0, margins=(12, 8, 12, 8)))


class PerfPage(Page):
    key, glyph, title, height = "perf", G.PULSE, "性能", 296

    def __init__(self, ctx):
        super().__init__(ctx)
        self.cpu = Meter("CPU", "#4f8cff")
        self.gpu = Meter("GPU", "#bf5af2")
        self.mem = Meter("内存", "#30d158")
        self.net = Card(radius=18)
        self.net_up = Label("", 12, W.Medium, num=True)
        self.net_dn = Label("", 12, W.Medium, num=True)
        self.disk = Label("", 11, level=3, num=True)
        self.sp_up = Sparkline(color=QtGui.QColor("#ff9f0a"))
        self.sp_dn = Sparkline(color=QtGui.QColor("#64d2ff"))
        for s in (self.sp_up, self.sp_dn):
            s.setFixedHeight(28)
        self.net.setLayout(vbox(hbox(Label("网络", 12, W.DemiBold, level=2), None, self.disk),
                                hbox(self.net_up, (self.sp_up, 1), spacing=6),
                                hbox(self.net_dn, (self.sp_dn, 1), spacing=6), spacing=2, margins=(12, 8, 12, 8)))
        self.top = Label("", 11.5, level=2, wrap=True)
        self.top.setFixedHeight(84)
        topcard = Card(radius=18)
        topcard.setLayout(vbox(Label("占用最高", 12, W.DemiBold, level=2), self.top, spacing=2, margins=(12, 8, 12, 8)))
        self.setLayout(vbox(hbox(self.cpu, self.gpu, self.mem, spacing=8),
                            hbox((self.net, 3), (topcard, 2), spacing=8), spacing=8))
        self.ttimer = QtCore.QTimer(self, interval=3000, timeout=self._top)
        for l in (self.net_up, self.net_dn):
            l.setFixedWidth(84)

    def set_data(self, d: dict):
        if not self.active:
            return
        h = d.get("history") or {}
        self.cpu.v.setText(f"{d.get('cpu', 0):.0f}%")
        self.cpu.spark.set_values(h.get("cpu") or [])
        cores = d.get("cpu_per_core") or []
        self.cpu.sub.setText(f"{len(cores)} 线程" if cores else "")
        g = d.get("gpu")
        self.gpu.v.setText("--" if g is None else f"{g:.0f}%")
        self.gpu.spark.set_values([x for x in (h.get("gpu") or []) if x is not None])
        gm = d.get("gpu_mem")
        self.gpu.sub.setText(f"显存 {fmt_bytes(gm)}" if gm else "")
        self.mem.v.setText(f"{d.get('mem_pct', 0):.0f}%")
        self.mem.spark.set_values(h.get("mem") or [])
        self.mem.sub.setText(f"{fmt_bytes(d.get('mem_used', 0))} / {fmt_bytes(d.get('mem_total', 0))}")
        self.net_up.setText(f"↑ {fmt_bytes(d.get('net_up', 0), True)}")
        self.net_dn.setText(f"↓ {fmt_bytes(d.get('net_down', 0), True)}")
        self.sp_up.set_values(h.get("net_up") or [])
        self.sp_dn.set_values(h.get("net_down") or [])
        self.disk.setText(f"磁盘 读 {fmt_bytes(d.get('disk_r', 0), True)} · 写 {fmt_bytes(d.get('disk_w', 0), True)}")

    def _top(self):
        def done(rows):
            if rows:
                self.top.setText("\n".join(f"{r['name'].removesuffix('.exe')[:18]:<18}  {r['cpu']:.1f}%  {fmt_bytes(r['mem'])}"
                                           for r in rows[:4]))
        run_bg(self.ctx.perf.top_processes, 4, on_done=done)

    def on_show(self):
        super().on_show()
        st = getattr(self.ctx.perf, "state", None)
        if st:
            self.set_data(st)
        self._top()
        self.ttimer.start()

    def on_hide(self):
        super().on_hide()
        self.ttimer.stop()
