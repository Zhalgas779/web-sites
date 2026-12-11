#!/usr/bin/env python3
"""WordSnap v9: use the Windows native RegisterHotKey message queue for global shortcuts."""
from __future__ import annotations
from pathlib import Path
import sys

def replace_method(source: str, start: str, end: str, body: str, label: str) -> str:
    if source.count(start) != 1:
        raise RuntimeError(f"{label}: expected one method start")
    a = source.index(start)
    b = source.find(end, a + len(start))
    if b < 0:
        raise RuntimeError(f"{label}: end marker not found")
    return source[:a] + body.rstrip() + "\n\n" + source[b:]

def patch(root: Path) -> None:
    path = root / "app" / "hotkeys.py"
    source = path.read_text(encoding="utf-8")

    init_old = '''        self._wheel_listener = None
        self.is_escape_suppress_active = None # callable() -> bool'''
    init_new = '''        self._wheel_listener = None
        self._native_hotkey_thread = None
        self._native_thread_id = None
        self._native_hotkey_registered = False
        self._native_hotkey_error = None
        self._native_mode = False
        self.is_escape_suppress_active = None # callable() -> bool'''
    if source.count(init_old) != 1:
        raise RuntimeError("HotkeyManager.__init__: expected initialization anchor once")
    source = source.replace(init_old, init_new, 1)

    native = r'''    def _write_hotkey_log(self, message: str):
        try:
            import os
            from datetime import datetime
            base = os.environ.get("APPDATA") or os.path.expanduser("~")
            folder = os.path.join(base, "WordSnap", "data")
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "hotkey_debug.log"), "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().isoformat(timespec='seconds')}] {message}\n")
        except Exception:
            pass

    def _native_hotkey_loop(self, vk: int, modifiers: int, ready):
        """Register Alt+Q on the Windows system and receive WM_HOTKEY on this thread."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        HOTKEY_ID = 0x5744
        WM_HOTKEY = 0x0312
        WM_QUIT = 0x0012
        registered = False
        try:
            user32.PeekMessageW.argtypes = (
                ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                wintypes.UINT, wintypes.UINT, wintypes.UINT
            )
            user32.PeekMessageW.restype = wintypes.BOOL
            user32.RegisterHotKey.argtypes = (
                wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT
            )
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = (
                ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                wintypes.UINT, wintypes.UINT
            )
            user32.GetMessageW.restype = ctypes.c_int
            user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
            user32.UnregisterHotKey.restype = wintypes.BOOL
            kernel32.GetCurrentThreadId.restype = wintypes.DWORD

            msg = wintypes.MSG()
            # Force creation of this thread's message queue before publishing its ID.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            self._native_thread_id = int(kernel32.GetCurrentThreadId())

            registered = bool(user32.RegisterHotKey(None, HOTKEY_ID, modifiers, vk))
            self._native_hotkey_registered = registered
            if not registered:
                self._native_hotkey_error = int(ctypes.get_last_error())
            ready.set()

            if not registered:
                return

            while True:
                result = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if result == 0:
                    break
                if result == -1:
                    self._native_hotkey_error = int(ctypes.get_last_error())
                    self._write_hotkey_log(
                        f"GetMessageW failed; WinError={self._native_hotkey_error}"
                    )
                    break
                if int(msg.message) == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    self._write_hotkey_log("WM_HOTKEY received by WordSnap")
                    self._fire()
        except Exception as exc:
            self._native_hotkey_error = repr(exc)
            self._native_hotkey_registered = False
            self._write_hotkey_log(f"Native hotkey thread exception: {exc!r}")
        finally:
            ready.set()
            if registered:
                try:
                    user32.UnregisterHotKey(None, HOTKEY_ID)
                except Exception:
                    pass

    def _stop_native_hotkey(self):
        thread = getattr(self, "_native_hotkey_thread", None)
        thread_id = getattr(self, "_native_thread_id", None)
        if thread is not None and thread.is_alive() and thread_id:
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.PostThreadMessageW.argtypes = (
                    wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
                )
                user32.PostThreadMessageW.restype = wintypes.BOOL
                user32.PostThreadMessageW(int(thread_id), 0x0012, 0, 0)
            except Exception as exc:
                self._write_hotkey_log(f"Could not stop native hotkey thread: {exc!r}")
            thread.join(timeout=2.0)
        self._native_hotkey_thread = None
        self._native_thread_id = None
        self._native_hotkey_registered = False
        self._native_mode = False

'''
    source = source.replace("    # ------------------------------------------------------------------\n    def start(self):\n", native + "    # ------------------------------------------------------------------\n    def start(self):\n", 1)

    start_body = r'''    def start(self):
        self.stop()
        self._req_mods, self._main_key = parse_hotkey(self.cfg.get("hotkey", "alt+q"))
        self._mods_down: set[str] = set()
        self._key_armed = True
        self._native_hotkey_error = None

        # Prefer the actual Windows global-hotkey registry for common chords.
        # This avoids depending on pynput's Alt-modifier event ordering.
        try:
            import sys
            import threading
            if sys.platform == "win32" and len(self._main_key) == 1 and self._main_key.isalnum():
                modifier_bits = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004}
                if self._req_mods and self._req_mods.issubset(modifier_bits):
                    flags = 0x4000  # MOD_NOREPEAT
                    for name in self._req_mods:
                        flags |= modifier_bits[name]
                    ready = threading.Event()
                    self._native_hotkey_thread = threading.Thread(
                        target=self._native_hotkey_loop,
                        args=(ord(self._main_key.upper()), flags, ready),
                        name="WordSnapNativeHotkey",
                        daemon=True,
                    )
                    self._native_hotkey_thread.start()
                    if ready.wait(3.0) and self._native_hotkey_registered:
                        self._native_mode = True
                        self._write_hotkey_log(
                            f"RegisterHotKey succeeded: {self.cfg.get('hotkey', 'alt+q')}"
                        )
                    else:
                        self._native_mode = False
                        self._write_hotkey_log(
                            f"RegisterHotKey failed for {self.cfg.get('hotkey', 'alt+q')}; "
                            f"error={self._native_hotkey_error!r}; using pynput fallback"
                        )
                        if self._native_hotkey_thread.is_alive():
                            self._stop_native_hotkey()
        except Exception as exc:
            self._native_mode = False
            self._write_hotkey_log(f"Native registration setup failed: {exc!r}")

        try:
            def kb_filter(msg, data):
                vk = int(getattr(data, "vkCode", -1))
                if vk == 0x1B and self.is_escape_suppress_active and self.is_escape_suppress_active():
                    if msg in (0x0100, 0x0104):
                        self.escaped.emit()
                    if self._kb:
                        self._kb.suppress_event()
                    return False
                return True

            def on_press(k):
                if k == keyboard.Key.esc:
                    if not self.is_escape_suppress_active or not self.is_escape_suppress_active():
                        self.escaped.emit()
                    return
                name = _MOD_KEYS.get(k)
                if name:
                    self._mods_down.add(name)
                    return
                # Keep the old pynput path as fallback if RegisterHotKey is unavailable.
                if (not self._native_mode and self._key_armed
                        and self._req_mods <= self._mods_down
                        and _key_matches(k, self._main_key)):
                    self._key_armed = False
                    self._fire()

            def on_release(k):
                name = _MOD_KEYS.get(k)
                if name:
                    self._mods_down.discard(name)
                elif _key_matches(k, self._main_key):
                    self._key_armed = True

            self._kb = keyboard.Listener(
                on_press=on_press,
                on_release=on_release,
                win32_event_filter=kb_filter
            )
            self._kb.daemon = True
            self._kb.start()
        except Exception as e:
            print("hotkey error:", e)
            self._write_hotkey_log(f"pynput keyboard listener failed: {e!r}")

        # Mouse wheel suppression remains unchanged.
        try:
            def mouse_filter(msg, data):
                if msg == 0x020A:
                    pt_x = getattr(getattr(data, "pt", None), "x", 0)
                    pt_y = getattr(getattr(data, "pt", None), "y", 0)
                    if self.is_wheel_suppress_active and self.is_wheel_suppress_active(pt_x, pt_y):
                        import ctypes
                        raw_data = getattr(data, "mouseData", 0)
                        delta = ctypes.c_short(raw_data >> 16).value
                        self.wheel_scrolled.emit(int(delta))
                        if self._wheel_listener:
                            self._wheel_listener.suppress_event()
                        return False
                return True

            self._wheel_listener = mouse.Listener(win32_event_filter=mouse_filter)
            self._wheel_listener.daemon = True
            self._wheel_listener.start()
        except Exception as e:
            print("mouse wheel listener error:", e)

        if self.cfg.get("mouse_hotkey_enabled") and self.cfg.get("mouse_hotkey_button") != "none":
            btn_name = self.cfg.get("mouse_hotkey_button", "middle")
            btn = {"middle": mouse.Button.middle,
                   "x1": getattr(mouse.Button, "x1", None),
                   "x2": getattr(mouse.Button, "x2", None)}.get(btn_name)
            mod = self.cfg.get("mouse_hotkey_modifier", "none")
            self._mod_down = {"value": mod == "none"}

            if mod != "none":
                mod_key = {"alt": keyboard.Key.alt, "ctrl": keyboard.Key.ctrl,
                           "shift": keyboard.Key.shift}[mod]
                def on_press(k):
                    if k in (mod_key, getattr(keyboard.Key, mod + "_l", None),
                             getattr(keyboard.Key, mod + "_r", None)):
                        self._mod_down["value"] = True
                def on_release(k):
                    if k in (mod_key, getattr(keyboard.Key, mod + "_l", None),
                             getattr(keyboard.Key, mod + "_r", None)):
                        self._mod_down["value"] = False
                self._alt_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
                self._alt_listener.daemon = True
                self._alt_listener.start()

            if btn is not None:
                def on_click(x, y, button, pressed):
                    if pressed and button == btn and self._mod_down["value"]:
                        self.triggered.emit(int(x), int(y))
                self._mouse = mouse.Listener(on_click=on_click)
                self._mouse.daemon = True
                self._mouse.start()'''
    source = replace_method(
        source,
        "    def start(self):",
        "    def stop(self):",
        start_body,
        "replace HotkeyManager.start"
    )

    stop_body = r'''    def stop(self):
        self._stop_native_hotkey()
        for listener in (self._kb, self._mouse, self._alt_listener, self._wheel_listener):
            if listener:
                try:
                    listener.stop()
                except Exception:
                    pass
        self._kb = self._mouse = self._alt_listener = self._wheel_listener = None'''
    source = replace_method(
        source,
        "    def stop(self):",
        "    def restart(self):",
        stop_body,
        "replace HotkeyManager.stop"
    )

    if "RegisterHotKey" not in source or "WM_HOTKEY" not in source:
        raise RuntimeError("Native hotkey markers missing after patch")
    compile(source, str(path), "exec")
    path.write_text(source, encoding="utf-8", newline="\n")

def main():
    if len(sys.argv) != 2:
        raise SystemExit("Usage: patch_register_hotkey_v9.py <WordSnap-source-root>")
    patch(Path(sys.argv[1]).resolve())
    print("v9 applied: Windows shortcuts are registered with RegisterHotKey and WM_HOTKEY.")

if __name__ == "__main__":
    main()
