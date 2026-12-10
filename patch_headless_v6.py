#!/usr/bin/env python3
"""WordSnap v6: remove every selector HWND and consume the complete Alt+Q chord."""
from __future__ import annotations
import re
import sys
from pathlib import Path

def replace_once(s: str, old: str, new: str, label: str) -> str:
    n = s.count(old)
    if n != 1:
        raise RuntimeError(f"{label}: expected exactly one match, found {n}")
    return s.replace(old, new, 1)

def replace_method(s: str, start: str, end: str, body: str, label: str) -> str:
    a = s.find(start)
    if a < 0:
        raise RuntimeError(f"{label}: start not found")
    b = s.find(end, a + len(start))
    if b < 0:
        raise RuntimeError(f"{label}: end not found")
    return s[:a] + body.rstrip() + "\n\n" + s[b:]

def patch_overlay(root: Path) -> None:
    p = root / "app" / "ui" / "overlay.py"
    s = p.read_text(encoding="utf-8")

    s = replace_once(
        s,
        "    ocr_ready = Signal(object, object)\n    selection_ready = Signal(str, str, int, int, int, int)\n    mouse_moved = Signal(int, int)\n",
        "    ocr_ready = Signal(object, object)\n    frame_ready = Signal(object, object)\n    selection_ready = Signal(str, str, int, int, int, int)\n",
        "selector signals"
    )
    s = replace_once(
        s,
        "        self.ocr_ready.connect(self._on_ocr_finished, Qt.QueuedConnection)\n        self.selection_ready.connect(self._dispatch_selection, Qt.QueuedConnection)\n        self.mouse_moved.connect(self._on_mouse_move, Qt.QueuedConnection)\n",
        "        self.ocr_ready.connect(self._on_ocr_finished, Qt.QueuedConnection)\n        self.frame_ready.connect(self._on_live_frame_ready, Qt.QueuedConnection)\n        self.selection_ready.connect(self._dispatch_selection, Qt.QueuedConnection)\n",
        "selector signal connections"
    )
    s = s.replace("        self._last_mouse = (0, 0)\n", "")
    pattern = re.compile(
        r"\n        from PySide6\.QtWidgets import QWidget\n"
        r"        from PySide6\.QtGui import QPainter, QColor, QPen\n\n"
        r"        class HoverWindow\(QWidget\):.*?"
        r"\n        self\._hover_window = HoverWindow\(\)\n",
        re.S
    )
    s, n = pattern.subn("\n        # Headless selector: deliberately create no QWidget/HWND over the game.\n", s, count=1)
    if n != 1:
        raise RuntimeError(f"HoverWindow block: expected one match, found {n}")

    s = replace_once(
        s,
        "        try:\n            self._hover_window.hide()\n        except Exception:\n            pass\n",
        "",
        "remove hover window hide"
    )

    lowlevel = r'''    def _low_level_mouse_proc(self, n_code, w_param, l_param):
        import ctypes
        HC_ACTION = 0
        WM_LBUTTONDOWN = 0x0201
        WM_LBUTTONUP = 0x0202
        if n_code == HC_ACTION and self._visible:
            try:
                data = ctypes.cast(l_param, ctypes.POINTER(self._MSLLHOOKSTRUCT)).contents
                x, y = int(data.pt.x), int(data.pt.y)
                message = int(w_param)
                if message == WM_LBUTTONDOWN:
                    item = self._find_item(x, y)
                    if item is not None:
                        self._pressed = ((x, y), item)
                        return 1
                elif message == WM_LBUTTONUP and self._pressed is not None:
                    (sx0, sy0), first_item = self._pressed
                    self._pressed = None
                    self._finish_selection(sx0, sy0, x, y, first_item)
                    return 1
            except Exception as exc:
                print("WordSnap mouse hook error:", exc)
        if self._user32:
            return self._user32.CallNextHookEx(self._hook, n_code, w_param, l_param)
        return 0'''
    s = replace_method(
        s,
        "    def _low_level_mouse_proc(self, n_code, w_param, l_param):",
        "    def _find_item(self, x, y):",
        lowlevel,
        "headless mouse hook"
    )
    s = replace_method(
        s,
        "    def _on_mouse_move(self, x, y):",
        "    def _dispatch_selection(self, word_text, context, sx, sy, sw, sh):",
        "    # No hover HWND and no per-mouse-move Qt signal: the selector remains invisible.\n",
        "remove hover painter callback"
    )
    s = replace_once(
        s,
        "    def _on_ocr_finished(self, lines, words):\n        self._scan_running = False\n        with self._lock:\n            self.lines = lines\n            self.words = words\n        x, y = self._last_mouse\n        self._on_mouse_move(x, y)\n",
        "    def _on_ocr_finished(self, lines, words):\n        self._scan_running = False\n        with self._lock:\n            self.lines = lines\n            self.words = words\n",
        "headless OCR completion"
    )
    refresh = r'''    def _refresh_live_frame(self):
        """Capture the next OCR frame on a worker thread, never on the Qt/UI thread."""
        if self._scan_running or self._closing or not self._visible:
            return
        self._scan_running = True
        cx = int(self.mon["left"] + self.mon["width"] // 2)
        cy = int(self.mon["top"] + self.mon["height"] // 2)

        def worker():
            try:
                from .. import capture
                image, monitor = capture.grab_monitor_at(cx, cy)
                self.frame_ready.emit(image, dict(monitor))
            except Exception as exc:
                print("Live Freeze background capture error:", exc)
                self.frame_ready.emit(None, None)

        import threading
        threading.Thread(target=worker, name="WordSnapLiveCapture", daemon=True).start()

    def _on_live_frame_ready(self, image, monitor):
        if not self._visible or image is None or monitor is None:
            self._scan_running = False
            return
        self.img = image
        self.mon = dict(monitor)
        self._scan_running = False
        self._start_ocr_thread()'''
    s = replace_method(
        s,
        "    def _refresh_live_frame(self):",
        "    def _request_close(self):",
        refresh,
        "background live capture"
    )

    if "_hover_window" in s or "mouse_moved" in s or "def _on_mouse_move" in s:
        raise RuntimeError("Headless selector verification failed: hover window references remain.")
    compile(s, str(p), "exec")
    p.write_text(s, encoding="utf-8", newline="\n")

def patch_hotkeys(root: Path) -> None:
    p = root / "app" / "hotkeys.py"
    s = p.read_text(encoding="utf-8")
    s = replace_once(
        s,
        "        self._key_armed = True  # защита от автоповтора при удержании\n        try:",
        "        self._key_armed = True  # защита от автоповтора при удержании\n"
        "        self._hotkey_main_vk = (ord(self._main_key.upper())\n"
        "                                if len(self._main_key) == 1 and self._main_key.isalnum() else None)\n"
        "        self._alt_chord_pending = False\n"
        "        self._alt_chord_replayed = False\n"
        "        self._alt_chord_fired = False\n"
        "        self._alt_key_vk = 0xA4\n"
        "        self._hotkey_main_suppressed = False\n"
        "        try:",
        "initialize full chord state"
    )
    filter_body = r'''            def kb_filter(msg, data):
                vk = int(getattr(data, "vkCode", -1))
                flags = int(getattr(data, "flags", 0))
                injected = bool(flags & 0x10)  # LLKHF_INJECTED
                if injected:
                    return True

                is_down = msg in (0x0100, 0x0104)  # WM_KEYDOWN / WM_SYSKEYDOWN
                is_up = msg in (0x0101, 0x0105)    # WM_KEYUP / WM_SYSKEYUP

                # Escape remains suppressible while a WordSnap popup/selector is open.
                if vk == 0x1B and self.is_escape_suppress_active and self.is_escape_suppress_active():
                    if is_down:
                        self.escaped.emit()
                    if self._kb:
                        self._kb.suppress_event()
                    return False

                alt_vks = (0x12, 0xA4, 0xA5)  # VK_MENU, VK_LMENU, VK_RMENU
                if "alt" in self._req_mods and vk in alt_vks:
                    if is_down:
                        if not self._alt_chord_pending:
                            self._alt_chord_pending = True
                            self._alt_chord_replayed = False
                            self._alt_chord_fired = False
                            self._alt_key_vk = vk
                            self._mods_down.add("alt")
                        if not self._alt_chord_replayed and self._kb:
                            self._kb.suppress_event()
                            return False
                    elif is_up and self._alt_chord_pending:
                        if self._alt_chord_replayed:
                            self._alt_chord_pending = False
                            self._alt_chord_replayed = False
                            self._mods_down.discard("alt")
                            return True
                        # An isolated Alt tap is replayed as a tap. For Alt+Q, the
                        # real modifier down/up are both consumed and never reach the game.
                        if not self._alt_chord_fired:
                            import ctypes
                            user32 = ctypes.windll.user32
                            user32.keybd_event(self._alt_key_vk, 0, 0, 0)
                            user32.keybd_event(self._alt_key_vk, 0, 0x0002, 0)
                        self._alt_chord_pending = False
                        self._alt_chord_replayed = False
                        self._alt_chord_fired = False
                        self._mods_down.discard("alt")
                        if self._kb:
                            self._kb.suppress_event()
                        return False

                if self._hotkey_main_vk is not None and vk == self._hotkey_main_vk:
                    if self._hotkey_main_suppressed and (is_down or is_up):
                        if is_up:
                            self._hotkey_main_suppressed = False
                            self._key_armed = True
                        if self._kb:
                            self._kb.suppress_event()
                        return False

                    if (is_down and self._alt_chord_pending and
                            not self._alt_chord_replayed and "alt" in self._req_mods):
                        self._alt_chord_fired = True
                        self._hotkey_main_suppressed = True
                        if self._key_armed:
                            self._key_armed = False
                            self._fire()
                        if self._kb:
                            self._kb.suppress_event()
                        return False

                # Preserve Alt+Tab, Alt+F4, Alt+Enter, etc. Delay the Alt-down event
                # until the next key tells us whether this is WordSnap's Alt+Q chord.
                if self._alt_chord_pending and not self._alt_chord_replayed and is_down:
                    modifier_vks = (0x10, 0x11, 0xA0, 0xA1, 0xA2, 0xA3)
                    if vk not in modifier_vks:
                        import ctypes
                        ctypes.windll.user32.keybd_event(self._alt_key_vk, 0, 0, 0)
                        self._alt_chord_replayed = True
                return True
'''
    s = replace_method(
        s,
        "            def kb_filter(msg, data):",
        "            def on_press(k):",
        filter_body,
        "keyboard low-level chord filter"
    )
    s = replace_once(
        s,
        "                if (self._key_armed and self._req_mods <= self._mods_down\n"
        "                        and _key_matches(k, self._main_key)):\n"
        "                    self._key_armed = False\n"
        "                    self._fire()\n",
        "                if sys.platform == \"win32\" and \"alt\" in self._req_mods:\n"
        "                    # Alt-based chords are fully handled by kb_filter above.\n"
        "                    return\n"
        "                if (self._key_armed and self._req_mods <= self._mods_down\n"
        "                        and _key_matches(k, self._main_key)):\n"
        "                    self._key_armed = False\n"
        "                    self._fire()\n",
        "disable duplicate pynput Alt trigger"
    )
    compile(s, str(p), "exec")
    p.write_text(s, encoding="utf-8", newline="\n")

def patch_popup(root: Path) -> None:
    p = root / "main.py"
    s = p.read_text(encoding="utf-8")
    old = '''                    HWND_TOPMOST = -1
                    SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW, SWP_NOACTIVATE = 0x0002, 0x0001, 0x0040, 0x0010
                    ctypes.windll.user32.SetWindowPos(int(self.popup.winId()), HWND_TOPMOST, 0, 0, 0, 0,
                                                     SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_NOACTIVATE)'''
    new = '''                    HWND_TOPMOST = -1
                    GWL_EXSTYLE = -20
                    WS_EX_NOACTIVATE = 0x08000000
                    u32 = ctypes.windll.user32
                    hwnd = int(self.popup.winId())
                    get_style = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
                    set_style = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
                    set_style(hwnd, GWL_EXSTYLE, get_style(hwnd, GWL_EXSTYLE) | WS_EX_NOACTIVATE)
                    SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW, SWP_NOACTIVATE = 0x0002, 0x0001, 0x0040, 0x0010
                    u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                     SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW | SWP_NOACTIVATE)'''
    s = replace_once(s, old, new, "popup hard no-activate style")
    compile(s, str(p), "exec")
    p.write_text(s, encoding="utf-8", newline="\n")

def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: patch_headless_v6.py <WordSnap-source-root>")
    root = Path(sys.argv[1]).resolve()
    patch_overlay(root)
    patch_hotkeys(root)
    patch_popup(root)
    print("v6 applied: no selector HWND, background capture, whole Alt+Q chord consumed.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
