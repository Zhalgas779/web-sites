#!/usr/bin/env python3
"""Patch WordSnap so the configured keyboard shortcut is consumed by WordSnap only."""
from pathlib import Path
import sys

def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: expected one match, found {count}")
    return text.replace(old, new, 1)

def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: patch_hotkey_suppress.py <WordSnap-source-root>")
    root = Path(sys.argv[1]).resolve()
    path = root / "app" / "hotkeys.py"
    if not path.is_file():
        raise RuntimeError(f"File not found: {path}")
    s = path.read_text(encoding="utf-8")

    s = replace_once(
        s,
        '        self._mods_down: set[str] = set()\n        self._key_armed = True  # защита от автоповтора при удержании\n        try:',
        '        self._mods_down: set[str] = set()\n'
        '        self._key_armed = True  # защита от автоповтора при удержании\n'
        '        # Windows virtual-key code for simple shortcuts such as Alt+Q.\n'
        '        self._hotkey_main_vk = (ord(self._main_key.upper())\n'
        '                                if len(self._main_key) == 1 and self._main_key.isalnum() else None)\n'
        '        self._hotkey_main_suppressed = False\n'
        '        try:',
        "initialize consumed-hotkey state"
    )

    old_filter = '''            def kb_filter(msg, data):
                # 0x1B = VK_ESCAPE
                if getattr(data, "vkCode", None) == 0x1B:
                    if self.is_escape_suppress_active and self.is_escape_suppress_active():
                        # WM_KEYDOWN = 0x0100, WM_SYSKEYDOWN = 0x0104
                        if msg in (0x0100, 0x0104):
                            self.escaped.emit()
                        if self._kb:
                            self._kb.suppress_event()
                        return False
                return True
'''
    new_filter = '''            def kb_filter(msg, data):
                # Consume the configured main key at the low-level Windows hook.
                # Without this, both WordSnap and the game receive Q in Alt+Q.
                vk = int(getattr(data, "vkCode", -1))
                is_down = msg in (0x0100, 0x0104)  # WM_KEYDOWN / WM_SYSKEYDOWN
                is_up = msg in (0x0101, 0x0105)    # WM_KEYUP / WM_SYSKEYUP

                if self._hotkey_main_vk is not None and vk == self._hotkey_main_vk:
                    if is_down and not self._hotkey_main_suppressed and self._req_mods <= self._mods_down:
                        self._hotkey_main_suppressed = True
                        self._key_armed = False
                        self._fire()
                    if self._hotkey_main_suppressed and (is_down or is_up):
                        if is_up:
                            self._hotkey_main_suppressed = False
                            self._key_armed = True
                        if self._kb:
                            self._kb.suppress_event()
                        return False

                # 0x1B = VK_ESCAPE
                if vk == 0x1B:
                    if self.is_escape_suppress_active and self.is_escape_suppress_active():
                        if is_down:
                            self.escaped.emit()
                        if self._kb:
                            self._kb.suppress_event()
                        return False
                return True
'''
    s = replace_once(s, old_filter, new_filter, "consume Alt+Q before game input")

    old_press = '''                if (self._key_armed and self._req_mods <= self._mods_down
                        and _key_matches(k, self._main_key)):
                    self._key_armed = False
                    self._fire()
'''
    new_press = '''                if (self._key_armed and self._req_mods <= self._mods_down
                        and _key_matches(k, self._main_key)):
                    # Fallback for platforms/events where the Win32 filter is unavailable.
                    self._key_armed = False
                    self._fire()
'''
    s = replace_once(s, old_press, new_press, "retain non-Windows fallback")

    path.write_text(s, encoding="utf-8", newline="\n")
    compile(s, str(path), "exec")
    print("Configured hotkey is now suppressed before reaching the active game.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
