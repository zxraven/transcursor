"""Overlay card, screen region selector, screen grab and test commands for Transcursor.

The tray app is tray_app.py (start it with lookup_tray.pyw). This module also has test commands:

    python lookup.py --selftest                          # translator check, no UI
    python lookup.py --words words_unresolved.txt        # evaluate a word list
    python lookup.py --image shot.png --point 120,60     # whole pipeline on a file
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time

import numpy as np

import lookup_core as lc

HERE = lc.app_dir()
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


def cursor_pos() -> tuple[int, int] | None:
    """Fast Win32 cursor position in physical screen coordinates."""
    if sys.platform != 'win32':
        return None
    import ctypes

    class _POINT(ctypes.Structure):
        _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]

    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return None


def crop_origin(cx: int, cy: int, w: int, h: int, vx: int, vy: int, vw: int, vh: int) -> tuple[int, int, int, int]:
    """Return clamped (left, top, width, height) of the w x h capture box centred on (cx, cy)."""
    cw = min(int(w), vw)
    ch = min(int(h), vh)
    left = int(min(max(cx - cw // 2, vx), vx + vw - cw))
    top = int(min(max(cy - ch // 2, vy), vy + vh - ch))
    return left, top, cw, ch


def grab_crop(sct, cx, cy, w, h):
    """BGR crop of w x h physical px centred on (cx, cy), clamped to the virtual screen."""
    mon = sct.monitors[0]
    left, top, cw, ch = crop_origin(cx, cy, w, h, mon['left'], mon['top'], mon['width'], mon['height'])
    shot = sct.grab({'left': left, 'top': top, 'width': cw, 'height': ch})
    return np.array(shot)[:, :, :3].copy(), left, top


def grab_rect(sct, left: int, top: int, width: int, height: int):
    """BGR capture of an arbitrary screen rectangle clamped to the virtual screen."""
    mon = sct.monitors[0]
    x0 = max(mon['left'], int(left))
    y0 = max(mon['top'], int(top))
    x1 = min(mon['left'] + mon['width'], int(left + width))
    y1 = min(mon['top'] + mon['height'], int(top + height))
    if x1 <= x0 or y1 <= y0:
        return None
    shot = sct.grab({'left': x0, 'top': y0, 'width': x1 - x0, 'height': y1 - y0})
    return np.array(shot)[:, :, :3].copy()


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
                if st.get('kind') == 'phrase':
                    w, h = self.render(st['tr'], '', maxw=int(self.cfg.get('phrase_max_width', 600)))
                else:
                    tr = st['tr'].lower()
                    ctx = st['ctx']
                    parts2 = lc.bold_parts(ctx, tr, st.get('aligned')) if ctx and self.cfg['bold_in_context'] else None
                    w, h = self.render(tr, ctx, bold1=self.cfg['bold_word'], parts2=parts2,
                                       maxw=int(self.cfg.get('card_max_width', 460)))
                self.place(st['pos'][0], st['pos'][1], w, h)
                self.root.deiconify()
        else:
            self.shown_seq = -1
            self.root.withdraw()
        self.root.after(40, self.tick)

    def run(self):
        self.root.mainloop()


class Reticle:
    """Subtle cursor-following overlay drawing four 5x5 px corner brackets around the OCR capture area.

    Transparent interior (LWA_COLORKEY), faint corners (LWA_ALPHA), click-through, topmost, no focus,
    and excluded from screen capture (WDA_EXCLUDEFROMCAPTURE) so OCR never reads it. Tk main thread only.
    """

    _KEY_HEX = '#010203'
    _KEY_BGR = 0x00030201    # COLORREF (BGR) matching #010203
    ARM = 5                  # 5x5 px corner brackets

    def __init__(self, parent, cfg: dict, is_active_fn, get_pos_fn=cursor_pos):
        import tkinter as tk
        self.cfg = cfg
        self.is_active = is_active_fn
        self.get_pos = get_pos_fn
        self.hwnd = 0
        self.visible = False
        self.last_origin: tuple[int, int] | None = None
        self.size = (0, 0)

        top = self.top = tk.Toplevel(parent)
        top.overrideredirect(True)
        top.attributes('-topmost', True)
        top.configure(bg=self._KEY_HEX)
        self.cv = tk.Canvas(top, bg=self._KEY_HEX, highlightthickness=0, bd=0)
        self.cv.pack()
        top.update_idletasks()
        self.affinity_ok = self._setup_window()
        self.apply_style()
        top.withdraw()
        parent.after(30, self.tick)

    def _setup_window(self) -> bool:
        if sys.platform != 'win32':
            return False
        import ctypes
        u = ctypes.windll.user32
        hwnd = self.hwnd = u.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        style = u.GetWindowLongW(hwnd, -20)
        # layered | transparent (click-through) | toolwindow (no taskbar) | noactivate
        u.SetWindowLongW(hwnd, -20, style | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)
        return bool(u.SetWindowDisplayAffinity(hwnd, 0x00000011))

    def _apply_layered_alpha(self):
        if sys.platform != 'win32' or not self.hwnd:
            return
        import ctypes
        pct = max(5, min(100, int(self.cfg.get('reticle_opacity', 35))))
        alpha = max(12, min(255, round(255 * pct / 100)))
        # LWA_COLORKEY (0x1) | LWA_ALPHA (0x2): interior fully transparent, corner brackets drawn at `alpha`
        ctypes.windll.user32.SetLayeredWindowAttributes(self.hwnd, self._KEY_BGR, alpha, 0x1 | 0x2)

    def apply_style(self):
        """Redraw the four corner brackets using current region_w/h, reticle width/height/thickness, color, opacity."""
        vx, vy, vw, vh = virtual_screen()
        w = min(int(self.cfg.get('region_w', 560)), vw)
        h = min(int(self.cfg.get('region_h', 150)), vh)
        color = self.cfg.get('reticle_color', '#a0a6ad')
        rw = max(2, min(int(self.cfg.get('reticle_width', self.ARM)), w // 2))
        rh = max(2, min(int(self.cfg.get('reticle_height', self.ARM)), h // 2))
        t = max(1, min(int(self.cfg.get('reticle_thickness', 1)), rw, rh))
        self.size = (w, h)
        self.cv.config(width=w, height=h)
        self.cv.delete('all')
        # Pixel-exact filled rectangles flush inside [0..w, 0..h] for all four corners
        rects = (
            # Top-left
            (0, 0, rw, t), (0, 0, t, rh),
            # Top-right
            (w - rw, 0, w, t), (w - t, 0, w, rh),
            # Bottom-left
            (0, h - t, rw, h), (0, h - rh, t, h),
            # Bottom-right
            (w - rw, h - t, w, h), (w - t, h - rh, w, h),
        )
        for x0, y0, x1, y1 in rects:
            self.cv.create_rectangle(x0, y0, x1, y1, fill=color, width=0)
        self._apply_layered_alpha()
        self.last_origin = None

    def _move(self, left: int, top: int, w: int, h: int):
        if sys.platform == 'win32' and self.hwnd:
            import ctypes
            # SWP_NOZORDER (0x04) | SWP_NOACTIVATE (0x10)
            ctypes.windll.user32.SetWindowPos(self.hwnd, 0, left, top, w, h, 0x0004 | 0x0010)
        else:
            self.top.geometry(f'{w}x{h}+{left}+{top}')

    def tick(self):
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        want = bool(self.cfg.get('reticle', True)) and self.affinity_ok and self.is_active()
        if want:
            pos = self.get_pos()
            if pos is not None:
                vx, vy, vw, vh = virtual_screen()
                left, top, w, h = crop_origin(pos[0], pos[1], self.cfg['region_w'], self.cfg['region_h'],
                                              vx, vy, vw, vh)
                if (w, h) != self.size:
                    self.apply_style()
                if not self.visible:
                    self.top.geometry(f'{w}x{h}+{left}+{top}')
                    self.top.deiconify()
                    self._apply_layered_alpha()
                    self.visible = True
                    self.last_origin = (left, top)
                elif self.last_origin != (left, top):
                    self._move(left, top, w, h)
                    self.last_origin = (left, top)
            self.top.after(20, self.tick)
        else:
            if self.visible:
                self.top.withdraw()
                self.visible = False
                self.last_origin = None
            self.top.after(100, self.tick)


class RegionSelector:
    """Fullscreen translucent overlay letting the user drag a screen rectangle for OCR translation.

    Runs on the Tk main thread. Esc or right-click cancels; releasing LMB after dragging >= 12x12 px
    hides the overlay, waits briefly for Windows to clear it, then calls on_selected(rect, end_pos).
    """

    def __init__(self, parent, on_selected, on_cancel):
        import tkinter as tk
        self.on_selected = on_selected
        self.on_cancel = on_cancel
        self.vx, self.vy, self.vw, self.vh = virtual_screen()
        self.start = None
        self.rect_id = None
        self._closed = False

        top = self.top = tk.Toplevel(parent)
        top.overrideredirect(True)
        top.attributes('-topmost', True)
        top.attributes('-alpha', 0.28)
        top.configure(bg='#111317')
        top.geometry(f'{self.vw}x{self.vh}+{self.vx}+{self.vy}')

        cv = self.cv = tk.Canvas(top, bg='#111317', highlightthickness=0, bd=0, cursor='crosshair')
        cv.pack(fill='both', expand=True)
        cv.bind('<ButtonPress-1>', self._press)
        cv.bind('<B1-Motion>', self._drag)
        cv.bind('<ButtonRelease-1>', self._release)
        cv.bind('<ButtonPress-3>', self._cancel)
        top.bind('<Escape>', self._cancel)
        top.bind('<FocusOut>', lambda e: None)
        top.update_idletasks()
        top.lift()
        top.focus_force()

    def _press(self, ev):
        self.start = (ev.x, ev.y)
        if self.rect_id is not None:
            self.cv.delete(self.rect_id)
        self.rect_id = self.cv.create_rectangle(ev.x, ev.y, ev.x, ev.y,
                                                outline='#40e070', width=2, fill='#40e070', stipple='gray25')

    def _drag(self, ev):
        if self.start and self.rect_id is not None:
            self.cv.coords(self.rect_id, self.start[0], self.start[1], ev.x, ev.y)

    def _release(self, ev):
        if self._closed or not self.start:
            return
        x0, y0 = self.start
        x1, y1 = ev.x, ev.y
        left = self.vx + min(x0, x1)
        top = self.vy + min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        end_pos = (self.vx + x1, self.vy + y1)
        self._closed = True
        self.top.withdraw()
        self.top.update()
        parent = self.top.master
        self.top.destroy()
        if w < 12 or h < 12:
            self.on_cancel()
            return
        # Give DWM a moment to remove the dim veil before mss grabs the pixels underneath
        parent.after(45, lambda: self.on_selected((left, top, w, h), end_pos))

    def _cancel(self, _ev=None):
        if self._closed:
            return
        self._closed = True
        self.top.destroy()
        self.on_cancel()


def _default_model_dir() -> str:
    for rel in (
        os.path.join('models', 'nllb-1.3b'),
        os.path.join('dist', 'Transcursor', 'models', 'nllb-1.3b'),
        os.path.join('models', 'quickmt-en-ru'),
        os.path.join('dist', 'Transcursor', 'models', 'quickmt-en-ru'),
    ):
        cand = os.path.join(HERE, rel)
        if os.path.exists(os.path.join(cand, 'model.bin')):
            return cand
    return os.path.join(HERE, 'models', 'nllb-1.3b')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--model-dir', default=_default_model_dir())
    ap.add_argument('--beam', type=int, default=2)
    ap.add_argument('--threads', type=int, default=4)
    ap.add_argument('--device', choices=['cpu', 'cuda', 'auto'], default='auto')
    ap.add_argument('--no-context', action='store_true')
    ap.add_argument('--stub', action='store_true', help='fake translator')
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--words', default='', help='file with words (first column), prints variants for each')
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
        for s in [
            'Hello world',
            'Please select a language to continue. Then click Finish.',
            'negative', 'situation', 'specialized', 'bank', 'understood', 'intended',
        ]:
            t = time.perf_counter()
            out = translate.word(s, 3) if ' ' not in s else [translate.line(s)]
            print(f"{s!r} -> {' | '.join(out)!r}  ({(time.perf_counter() - t) * 1000:.0f} ms)")
        return

    if args.image:
        from PIL import Image
        ocr = lc.Ocr(threads=args.threads)
        img = np.array(Image.open(args.image).convert('RGB'))[:, :, ::-1].copy()
        if args.point:
            x, y = (float(v) for v in args.point.split(','))
            ocr.pick(img, x, y)   # warm up
            print(lc.lookup(ocr, translate, img, x, y, context=not args.no_context))
        else:
            txt = ocr.read_region(img)
            print('OCR:', txt)
            print('RU :', translate.line(txt) if txt else '')
        return
    ap.print_help()


if __name__ == '__main__':
    main()
