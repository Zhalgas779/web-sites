#!/usr/bin/env python3
"""WordSnap v7: pass the complete screen OCR to AI to recover wrapped paragraphs."""
from __future__ import annotations
from pathlib import Path
import sys

def once(s: str, old: str, new: str, label: str) -> str:
    n = s.count(old)
    if n != 1:
        raise RuntimeError(f"{label}: expected exactly one match, found {n}")
    return s.replace(old, new, 1)

def method(s: str, start: str, end: str, body: str, label: str) -> str:
    if s.count(start) != 1:
        raise RuntimeError(f"{label}: expected exactly one method start")
    a=s.index(start)
    b=s.find(end,a+len(start))
    if b<0:
        raise RuntimeError(f"{label}: end marker not found")
    return s[:a]+body.rstrip()+"\n\n"+s[b:]

def patch_overlay(root: Path):
    p=root/"app"/"ui"/"overlay.py"
    s=p.read_text(encoding="utf-8")
    s=once(s,
        "    selection_ready = Signal(str, str, int, int, int, int)\n",
        "    selection_ready = Signal(str, str, str, int, int, int, int)\n",
        "extend selection signal")
    body = r'''    def _finish_selection(self, x0, y0, x1, y1, first_item):
        from PySide6.QtCore import QRect
        from .. import ocr

        drag = (abs(x1 - x0) >= 6 or abs(y1 - y0) >= 6)
        if drag:
            select_rect = QRect(min(x0, x1), min(y0, y1),
                                abs(x1 - x0) + 1, abs(y1 - y0) + 1)
            with self._lock:
                selected = [item for item in self.words if select_rect.intersects(item[2])]
        else:
            selected = [first_item]
        if not selected:
            selected = [first_item]

        selected.sort(key=lambda item: (item[1].y, item[2].x()))
        clean_words = [ocr.clean_word(item[0].text) for item in selected]
        clean_words = [w for w in clean_words if w]
        if not clean_words:
            return

        clicked_word = ocr.clean_word(first_item[0].text) or clean_words[0]
        min_x = min(item[2].x() for item in selected)
        min_y = min(item[2].y for item in selected)
        max_x = max(item[2].x() + item[2].width() for item in selected)
        max_y = max(item[2].y() + item[2].height() for item in selected)
        physical_rect = QRect(min_x, min_y, max_x - min_x, max_y - min_y)

        word, line, _ = first_item
        local_block = ocr.paragraph_around(self.lines, line, word)

        # Complete OCR dump is sent as a second source so the AI can recover
        # wrapped lines that geometry-based paragraph grouping may split apart.
        screen_rows = []
        for row in sorted(self.lines, key=lambda item: (float(item.y), float(item.x))):
            text = (getattr(row, "text", "") or "").strip()
            if text and text not in screen_rows:
                screen_rows.append(text)
        full_screen_ocr = "\n".join(screen_rows)
        if len(full_screen_ocr) > 12000:
            anchor = (local_block or line.text or "").strip()
            pos = full_screen_ocr.casefold().find(anchor.casefold()) if anchor else -1
            start = max(0, pos - 4000) if pos >= 0 else 0
            full_screen_ocr = full_screen_ocr[start:start + 12000]

        ai_context = (
            "LOCAL OCR BLOCK NEAR SELECTED WORD:\n" + (local_block or line.text or "") +
            "\n\nALL OCR TEXT FROM THIS SCREEN:\n" + full_screen_ocr
        )
        sx, sy, sw, sh = self._display_rect(physical_rect)
        self.selection_ready.emit(clicked_word, local_block, ai_context, sx, sy, sw, sh)'''
    s=method(s,"    def _finish_selection(self, x0, y0, x1, y1, first_item):",
             "    def _display_rect(self, physical_rect):",body,"full screen OCR in selection")
    dispatch = r'''    def _dispatch_selection(self, word_text, context, ai_context, sx, sy, sw, sh):
        if self.on_word_clicked and word_text:
            self.on_word_clicked(word_text, context, ai_context, sx, sy, sw, sh)'''
    s=method(s,"    def _dispatch_selection(self, word_text, context, sx, sy, sw, sh):",
             "    def _start_ocr_thread(self):",dispatch,"dispatch full screen OCR")
    compile(s,str(p),"exec")
    p.write_text(s,encoding="utf-8",newline="\n")

def patch_main(root: Path):
    p=root/"main.py"
    s=p.read_text(encoding="utf-8")
    s=once(s,
        "        def on_word_clicked(w_clean: str, paragraph: str, sx: int, sy: int, w: int, h: int):",
        "        def on_word_clicked(w_clean: str, paragraph: str, ai_context: str, sx: int, sy: int, w: int, h: int):",
        "callback full OCR argument")
    s=once(s,
        "            self._start_lookup_jobs(w_clean, paragraph, app_name, order)",
        "            self._start_lookup_jobs(w_clean, paragraph, app_name, order, ai_sentence=ai_context)",
        "pass complete OCR only to AI")
    s=once(s,
        "    def _start_lookup_jobs(self, w_clean: str, sentence: str, app_name: str, order: list[str]):",
        "    def _start_lookup_jobs(self, w_clean: str, sentence: str, app_name: str, order: list[str], ai_sentence: str = \"\"):",
        "AI context parameter")
    s=once(s,
        "        self._last_lookup_sentence = sentence\n",
        "        self._last_lookup_sentence = sentence\n        ai_sentence = ai_sentence or sentence\n",
        "initialize separate AI context")
    s=once(s,
        "                tr = gem.translate_sentence(sentence, tgt, w_clean, app_name)",
        "                tr = gem.translate_sentence(ai_sentence, tgt, w_clean, app_name)",
        "translator full screen OCR")
    s=once(s,
        "                data = gem.lookup_word(w_clean, sentence, lk[\"def_lang\"],\n                                       lk[\"word_trans_lang\"], app_name)",
        "                data = gem.lookup_word(w_clean, ai_sentence, lk[\"def_lang\"],\n                                       lk[\"word_trans_lang\"], app_name)",
        "Looktionary full screen OCR")
    compile(s,str(p),"exec")
    p.write_text(s,encoding="utf-8",newline="\n")

def patch_gemini(root: Path):
    p=root/"app"/"gemini.py"
    s=p.read_text(encoding="utf-8")
    s=once(s,
        '            f"Затем переведи восстановленный текст на язык [{target_lang}] — естественно, грамотно "\n'
        '            f"и литературно. Переводи СМЫСЛ, не транслитерируй и не копируй исходные буквы.\\n"\n',
        '            "Вход может содержать локальный OCR-блок и полный OCR-текст экрана. Сначала используй локальный блок, "\n'
        '            "затем проверь весь экран и восстанови все строки полного абзаца, включая переносы строк. "\n'
        '            "Не ограничивайся строкой, где встретилось выбранное слово; игнорируй независимые меню, кнопки и карточки.\\n"\n'
        '            f"Переведи ТОЛЬКО полный абзац, содержащий выбранное слово «{word}», на язык [{target_lang}] — "\n'
        '            "естественно, грамотно и литературно. Переводи СМЫСЛ, не транслитерируй и не копируй исходные буквы.\\n"\n',
        "translator full paragraph prompt")

    s=once(s,
        "Контекст (с экрана приложения",
        "OCR-контекст (локальный блок и полный текст экрана; используй оба для восстановления абзаца) с экрана приложения",
        "rename OCR context field")
    s=once(s,
        '            "Дай точное значение слова именно в данном контексте.\\n"\n',
        '            "Дай точное значение слова именно в данном контексте.\\n"\n'
        '            "Найди полный абзац, содержащий выбранное слово. Используй локальный OCR-блок, чтобы найти место, "\n'
        '            "и полный текст экрана, чтобы восстановить пропущенные строки и переносы. Верни весь абзац, "\n'
        '            "а не одну строку; исключи соседние независимые кнопки, меню и карточки.\\n"\n',
        "Looktionary paragraph reconstruction instructions")
    marker = """            f'  "context_translation":"""
    insert = """            '  "context_used": "полный исходный абзац из OCR целиком, с восстановленными строками переноса",\\n'
            f'  "context_translation":"""
    s=once(s,marker,insert,"add context_used field to schema")
    s=once(s,
        '        res.setdefault("dict_form", word)\n',
        '        res.setdefault("dict_form", word)\n        res.setdefault("context_used", sentence)\n',
        "context_used fallback")
    compile(s,str(p),"exec")
    p.write_text(s,encoding="utf-8",newline="\n")

def patch_popup(root: Path):
    p=root/"app"/"ui"/"popup.py"
    s=p.read_text(encoding="utf-8")
    s=once(s,
        '        source_context = (getattr(self, "_current_context", "") or data.get("context_used") or "").strip()',
        '        source_context = (data.get("context_used") or getattr(self, "_current_context", "") or "").strip()',
        "show AI-restored paragraph")
    compile(s,str(p),"exec")
    p.write_text(s,encoding="utf-8",newline="\n")

def main():
    if len(sys.argv)!=2:
        raise SystemExit("Usage: patch_screen_context_v7.py <WordSnap-source-root>")
    root=Path(sys.argv[1]).resolve()
    patch_overlay(root)
    patch_main(root)
    patch_gemini(root)
    patch_popup(root)
    print("v7 applied: full-screen OCR is passed to AI; the exact restored paragraph is displayed.")
if __name__=="__main__":
    main()
