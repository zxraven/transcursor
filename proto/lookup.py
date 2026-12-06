"""Overlay card, screen grab and test commands for the word-under-cursor translator.

The tray app is tray_app.py (start it with lookup_tray.pyw). This module also has two test commands:

    python lookup.py --selftest                          # translator check, no UI
    python lookup.py --image shot.png --point 120,60     # whole pipeline on a file
"""
from __future__ import annotations

import argparse
import os
import sys
import logging
import time

import numpy as np

import lookup_core as lc

HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger('lookup_tray')

FALLBACK_FONT = 'Tahoma'


def set_dpi_aware():
    if sys.platform != 'win32':
        return 1.0
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        return ctypes.windll.user32.GetDpiForSystem() / 96.0
    except Exception:
        return 1.0


def virtual_screen():
    if sys.platform == 'win32':
        import ctypes
        u = ctypes.windll.user32
        return u.GetSystemMetrics(76), u.GetSystemMetrics(77), u.GetSystemMetrics(78), u.GetSystemMetrics(79)
    return 0, 0, 1920, 1080


def grab_crop(sct, cx, cy, w, h):
    """BGR crop of w x h physical px centred on (cx, cy), clamped to the virtual screen."""
    mon = sct.monitors[0]
    left = int(min(max(cx - w // 2, mon['left']), mon['left'] + mon['width'] - w))
    top = int(min(max(cy - h // 2, mon['top']), mon['top'] + mon['height'] - h))
    shot = sct.grab({'left': left, 'top': top, 'width': w, 'height': h})
    return np.array(shot)[:, :, :3].copy(), left, top


class Card:
    """Rounded card with two lines of text, topmost, click-through, no focus, excluded from screen capture.
    Look (font, size, colors, padding) comes from `cfg` (see app_settings.py) and can be re-applied live.
    Reads `state` (dict) under `lock` every 40 ms; Tk main thread only."""

    def __init__(self, state, lock, dpi_scale, cfg):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tkfont = tkfont
        self.state, self.lock, self.cfg = state, lock, cfg
        self.s = max(1.0, dpi_scale)
        self.hwnd = 0
        self.root = r = tk.Tk()
        r.overrideredirect(True)
        r.attributes('-topmost', True)
        self.font = tkfont.Font(root=r)
        self.font_b = tkfont.Font(root=r, weight='bold')
        self.cv = tk.Canvas(r, highlightthickness=0, bd=0)
        self.cv.pack()
        self.apply_style()
        r.update_idletasks()
        self.affinity_ok = self._setup_window()
        r.withdraw()
        self.shown_seq = -1
        r.after(40, self.tick)

    def apply_style(self):
        """(Re)read font, size and colors from cfg. The next card shown uses them."""
        c = self.cfg
        family = c['font']
        try:
            if family not in set(self.tkfont.families(self.root)):
                log.warning('font %r is not installed, using %s', family, FALLBACK_FONT)
                family = FALLBACK_FONT
        except Exception:
            pass
        # negative size = pixels, so the look does not depend on Tk's point scaling
        size = -max(6, round(c['font_size'] * 96 / 72 * self.s))
        self.font.configure(family=family, size=size)
        self.font_b.configure(family=family, size=size, weight='bold')
        self.root.configure(bg=c['background'])
        self.cv.configure(bg=c['background'])
        self.shown_seq = -1     # redraw whatever is on screen

    def _setup_window(self) -> bool:
        if sys.platform != 'win32':
            return False
        import ctypes
        u = ctypes.windll.user32
        hwnd = self.hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = u.GetWindowLongW(hwnd, -20)
        # layered | transparent (click-through) | toolwindow (no taskbar) | noactivate
        u.SetWindowLongW(hwnd, -20, style | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)
        u.SetLayeredWindowAttributes(hwnd, 0, 255, 2)   # a layered window needs this call to be drawn
        # WDA_EXCLUDEFROMCAPTURE: the card never shows up in our own screen grab (Windows 10 2004+)
        return bool(u.SetWindowDisplayAffinity(hwnd, 0x00000011))

    def _measure(self, text, bold):
        return (self.font_b if bold else self.font).measure(text)

    def _draw(self, parts, x0, y0, maxw):
        """Draw (text, bold) parts word-wrapped at maxw; -> (right edge, bottom edge)."""
        items, width, n = lc.flow_layout(parts, self._measure, maxw)
        ls = self.font.metrics('linespace')
        for x, line, text, bold in items:
            self.cv.create_text(x0 + x, y0 + line * ls, text=text, font=self.font_b if bold else self.font,
                                fill=self.cfg['text_color'], anchor='nw')
        return x0 + width, y0 + n * ls

    def render(self, line1: str, line2: str, bold1: bool = False, parts2=None, maxw: int = 460):
        s, c = self.s, self.cfg
        padx, pady, maxw = round(c['padding_x'] * s), round(c['padding_y'] * s), int(maxw * s)
        self.cv.delete('all')
        right, bottom = self._draw([(line1, bold1)], padx, pady, maxw)
        if line2:
            r2, bottom = self._draw(parts2 or [(line2, False)], padx, bottom - int(s), maxw)
            right = max(right, r2)
        w, h = int(right + padx), int(bottom + pady)
        self.cv.config(width=w, height=h)
        self.root.update_idletasks()
        return w, h

    def _round(self, w, h):
        if sys.platform != 'win32' or not self.hwnd:
            return
        import ctypes
        d = int(10 * self.s)   # corner diameter: slightly rounded
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d)
        ctypes.windll.user32.SetWindowRgn(self.hwnd, rgn, True)   # the system owns the region now

    def place(self, cx, cy, w, h):
        s = self.s
        vx, vy, vw, vh = virtual_screen()
        if self.affinity_ok:
            x, y = cx + int(18 * s), cy + int(24 * s)
        else:   # the card could be read by OCR: keep it outside the captured crop
            x, y = cx + int(18 * s), cy + self.cfg['region_h'] // 2 + int(10 * s)
        if x + w > vx + vw:
            x = cx - w - int(18 * s)
        if y + h > vy + vh:
            y = cy - h - int(14 * s)
        x = max(vx, min(x, vx + vw - w))
        y = max(vy, min(y, vy + vh - h))
        self.root.geometry(f'{w}x{h}+{x}+{y}')
        self._round(w, h)

    def tick(self):
        with self.lock:
            st = dict(self.state)
        if st.get('quit'):
            self.root.destroy()
            return
        if st.get('visible'):
            if st['seq'] != self.shown_seq:
                self.shown_seq = st['seq']
                tr, ctx = st['tr'].lower(), st['ctx'].lower()
                if st.get('kind') == 'phrase':
                    w, h = self.render(tr, '', maxw=600)
                else:
                    parts2 = lc.mark_bold(ctx, tr.split(' | ')) if ctx and self.cfg['bold_in_context'] else None
                    w, h = self.render(tr, ctx, bold1=self.cfg['bold_word'], parts2=parts2)
                self.place(st['pos'][0], st['pos'][1], w, h)
                self.root.deiconify()
        else:
            self.shown_seq = -1
            self.root.withdraw()
        self.root.after(40, self.tick)

    def run(self):
        self.root.mainloop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--model-dir', default=os.path.join(HERE, 'models', 'quickmt-en-ru'))
    ap.add_argument('--beam', type=int, default=2)
    ap.add_argument('--threads', type=int, default=4)
    ap.add_argument('--device', choices=['cpu', 'cuda', 'auto'], default='cpu')
    ap.add_argument('--no-context', action='store_true')
    ap.add_argument('--stub', action='store_true', help='fake translator')
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--words', default='', help='file with words (first column), prints 3 variants for each')
    ap.add_argument('--variants', type=int, default=3)
    ap.add_argument('--list-fonts', action='store_true', help='print installed font names for settings.ini')
    ap.add_argument('--image', default='')
    ap.add_argument('--point', default='')
    args = ap.parse_args()

    if args.list_fonts:
        import tkinter as tk
        from tkinter import font as tkfont
        r = tk.Tk()
        r.withdraw()
        print('\n'.join(sorted(set(tkfont.families(r)), key=str.lower)))
        return

    translate = lc.StubTranslator() if args.stub else lc.make_translator(args.model_dir, args.beam, args.threads, args.device)

    if args.words:
        for line in open(args.words, encoding='utf-8'):
            w = line.split('\t')[0].strip()
            if not w or w.startswith('#'):
                continue
            t = time.perf_counter()
            out = translate.word(w, args.variants)
            print(f"{w!r} -> {' | '.join(out)!r}  ({(time.perf_counter() - t) * 1000:.0f} ms)")
        return

    if args.selftest:
        for s in ['Hello world', 'Please select a language to continue', 'negative', 'situation', 'specialized',
                  'bank', 'understood', 'intended']:
            t = time.perf_counter()
            out = translate.word(s, 3) if ' ' not in s else [translate.line(s)]
            print(f"{s!r} -> {' | '.join(out)!r}  ({(time.perf_counter() - t) * 1000:.0f} ms)")
        return

    if args.image:
        from PIL import Image
        ocr = lc.Ocr()
        img = np.array(Image.open(args.image).convert('RGB'))[:, :, ::-1].copy()
        x, y = (float(v) for v in args.point.split(','))
        ocr.pick(img, x, y)   # warm up
        print(lc.lookup(ocr, translate, img, x, y, context=not args.no_context))
        return
    ap.print_help()


if __name__ == '__main__':
    main()
