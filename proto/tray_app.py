"""Tray app: translates the English word under the cursor, in a card next to the cursor.

A tray icon is the whole UI. Gray dot = continuous mode off, green dot = on.
Menu: the hotkey setting (toggles continuous mode) and Exit. Everything else is in settings.ini next to the app.
Start it with lookup_tray.pyw (no console window). Logs: lookup_tray.log (timings and errors, no screen text).
"""
from __future__ import annotations

import json
import logging
import math
import os
import queue
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from types import SimpleNamespace

import app_settings as st
import lookup as lk
import lookup_core as lc

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(HERE, 'lookup_tray.log')
DEFAULTS = st.DEFAULTS

log = logging.getLogger('lookup_tray')


# ------------------------------------------------------------------ hotkey

MOD_ORDER = ('ctrl', 'alt', 'shift', 'win')
_MOD_BASE = {'ctrl': 'ctrl', 'alt': 'alt', 'shift': 'shift', 'cmd': 'win'}


def mod_of(key):
    """'ctrl' / 'alt' / 'shift' / 'win' for a modifier key (left, right or AltGr), else None."""
    name = getattr(key, 'name', None) or ''
    return _MOD_BASE.get(name.split('_')[0])


def key_id(key):
    """Layout independent name of a non-modifier key: 'a'..'z', '0'..'9', 'f9', 'space', ..."""
    name = getattr(key, 'name', None)
    if name:
        return name
    vk = getattr(key, 'vk', None)
    if vk is not None:
        if 0x41 <= vk <= 0x5A:
            return chr(vk).lower()
        if 0x30 <= vk <= 0x39:
            return chr(vk)
        if 0x60 <= vk <= 0x69:
            return f'num{vk - 0x60}'
        return f'vk{vk}'
    ch = getattr(key, 'char', None)
    return ch.lower() if ch else None


def parse_hotkey(s: str):
    parts = [p for p in s.lower().replace(' ', '').split('+') if p]
    mods = frozenset(p for p in parts if p in MOD_ORDER)
    keys = [p for p in parts if p not in MOD_ORDER]
    if len(keys) != 1:
        raise ValueError(f'bad hotkey: {s!r}')
    return mods, keys[0]


def format_hotkey(mods, key) -> str:
    return '+'.join([m for m in MOD_ORDER if m in mods] + [key])


def display_hotkey(s: str) -> str:
    mods, key = parse_hotkey(s)
    k = key.upper() if len(key) == 1 or re.fullmatch(r'f\d{1,2}', key) else key.capitalize()
    return '+'.join([m.capitalize() for m in MOD_ORDER if m in mods] + [k])


def valid_hotkey(mods, key) -> bool:
    """A modifier is required, so plain typing never toggles the mode; F1..F24 may stand alone."""
    return bool(key) and (len(mods) >= 1 or bool(re.fullmatch(r'f\d{1,2}', key)))


class Hotkeys:
    """Global key listener callbacks: toggles on the configured hotkey, or reports a combination while capturing."""

    def __init__(self, hotkey: str, on_toggle, on_capture):
        self.mods, self.key = parse_hotkey(hotkey)
        self.held: set[str] = set()
        self.down = False
        self.capturing = False
        self.on_toggle = on_toggle
        self.on_capture = on_capture

    def set(self, hotkey: str):
        self.mods, self.key = parse_hotkey(hotkey)

    def press(self, key):
        m = mod_of(key)
        if m:
            self.held.add(m)
            return
        k = key_id(key)
        if k is None:
            return
        if self.capturing:
            if k == 'esc' and not self.held:
                self.on_capture(None)
            else:
                self.on_capture((frozenset(self.held), k))
            return
        if k == self.key and frozenset(self.held) == self.mods and not self.down:
            self.down = True     # auto-repeat of a held key must not toggle again
            self.on_toggle()

    def release(self, key):
        m = mod_of(key)
        if m:
            self.held.discard(m)
        elif key_id(key) == self.key:
            self.down = False


# ------------------------------------------------------------------ tray icon

def make_icon(on: bool):
    """A dot: green when continuous mode is on, gray when off. Dark ring so it shows on any taskbar."""
    from PIL import Image, ImageDraw
    S = 256
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((22, 22, S - 22, S - 22), fill=(236, 238, 240, 255))      # light outer ring
    d.ellipse((38, 38, S - 38, S - 38), fill=(24, 27, 31, 255))         # dark ring
    d.ellipse((56, 56, S - 56, S - 56), fill=(46, 204, 85, 255) if on else (140, 146, 153, 255))
    return im.resize((64, 64), Image.LANCZOS)


# ------------------------------------------------------------------ clipboard (Windows)

_PRIVATE_FORMATS = ('ExcludeClipboardContentFromMonitorProcessing', 'Clipboard Viewer Ignore')
_private_ids = None


def clip_sequence() -> int:
    """Changes every time anyone puts something on the clipboard. Reading it needs no hook and no clipboard access."""
    if sys.platform != 'win32':
        return 0
    import ctypes
    return ctypes.windll.user32.GetClipboardSequenceNumber()


def clip_is_private() -> bool:
    """Password managers mark secrets with these formats so that clipboard tools skip them."""
    global _private_ids
    if sys.platform != 'win32':
        return False
    import ctypes
    u = ctypes.windll.user32
    if _private_ids is None:
        _private_ids = [u.RegisterClipboardFormatW(n) for n in _PRIVATE_FORMATS]
    return any(u.IsClipboardFormatAvailable(i) for i in _private_ids)


# ------------------------------------------------------------------ worker

def run_worker(app, get_pos=None, grab=None, sleep=time.sleep):
    """Continuous mode: when the cursor rests on a new spot, grab a crop, OCR, translate, publish to the card."""
    cfg = app.cfg
    if get_pos is None:
        from pynput import mouse
        ctrl = mouse.Controller()
        get_pos = lambda: ctrl.position
    if grab is None:
        import mss
        sct = mss.mss()   # created in this thread: mss handles are thread-local on Windows
        grab = lambda cx, cy: lk.grab_crop(sct, cx, cy, cfg['region_w'], cfg['region_h'])
    last_pos = get_pos()
    last_move = time.time()
    lookup_pos = None
    shown_pos = None
    was_on = False
    while not app.stop.is_set():
        try:
            if not app.ready.is_set():
                sleep(0.1)
                continue
            now = time.time()
            pos = get_pos()
            if math.hypot(pos[0] - last_pos[0], pos[1] - last_pos[1]) > 3:
                last_pos, last_move = pos, now
            on = app.mode.is_set()
            if not on:
                if was_on:
                    app.hide()
                    lookup_pos = shown_pos = None
                was_on = False
                sleep(0.05)
                continue
            forced = not was_on
            was_on = True
            ph = app.phrase_pos()
            if ph:      # a phrase card is up: it closes when the mouse moves, and no word lookups meanwhile
                if math.hypot(pos[0] - ph[0], pos[1] - ph[1]) > cfg['phrase_close_px']:
                    app.hide()
                    lookup_pos = shown_pos = None     # the next rest of the cursor looks the word up again
                sleep(0.025)
                continue
            moved = lookup_pos is None or math.hypot(pos[0] - lookup_pos[0], pos[1] - lookup_pos[1]) > 6
            if shown_pos and math.hypot(pos[0] - shown_pos[0], pos[1] - shown_pos[1]) > 40:
                app.hide()           # the card would point at a word the cursor has left
                shown_pos = None
            if forced or (moved and now - last_move >= cfg['dwell']):
                lookup_pos = pos
                t0 = time.perf_counter()
                img, left, top = grab(pos[0], pos[1])
                t1 = time.perf_counter()
                res = lc.lookup(app.ocr, app.translate, img, pos[0] - left, pos[1] - top, context=cfg['context'], variants=cfg['variants'])
                if app.phrase_pos():
                    pass        # a phrase card appeared while we were working: it wins
                elif res.hit:
                    app.show(app.next_seq(), res.word_ru, res.line_ru, pos)
                    shown_pos = pos
                else:
                    app.hide()
                    shown_pos = None
                msg = (f"lookup found={bool(res.hit)} grab={(t1 - t0) * 1000:.0f}ms "
                       f"ocr={res.ms_ocr:.0f}ms translate={res.ms_tr:.0f}ms")
                if cfg['verbose'] and res.hit:
                    msg += f" | {res.hit.word!r} -> {res.word_ru!r} / {res.line_ru!r}"
                log.info(msg)
            sleep(0.025)
        except Exception:
            log.exception('worker error')
            sleep(0.5)


# ------------------------------------------------------------------ app

class App:
    def __init__(self, cfg: dict, dpi_scale: float):
        self.cfg = cfg
        self.dpi = dpi_scale
        self.state: dict = {'visible': False, 'seq': 0}
        self.lock = threading.Lock()
        self.mode = threading.Event()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.cmdq: queue.Queue = queue.Queue()
        self.ocr = None
        self.translate = None
        self.icon = None
        self.card = None
        self.dialog = None
        self.status_label = None
        self.hotkeys = Hotkeys(cfg['hotkey'], self.toggle, lambda combo: self.cmdq.put(('captured', combo)))
        self._images = {}
        self.settings_mtime = st.mtime()
        self._poll_n = 0
        self._seq = 0
        self.clip_seq = clip_sequence()
        self.clip_fails = 0
        self.mouse = None

    # -- card state (called from the worker thread)
    def show(self, seq, tr, ctx, pos, kind='word'):
        with self.lock:
            self.state.update(visible=True, seq=seq, tr=tr, ctx=ctx, pos=pos, kind=kind)

    def next_seq(self):
        with self.lock:
            self._seq += 1
            return self._seq

    def phrase_pos(self):
        """Position of the visible phrase card, or None."""
        with self.lock:
            st_ = self.state
            return tuple(st_['pos']) if st_.get('visible') and st_.get('kind') == 'phrase' else None

    def hide(self):
        with self.lock:
            self.state['visible'] = False

    # -- mode
    def toggle(self):
        if self.mode.is_set():
            self.mode.clear()
        else:
            self.mode.set()
        log.info('continuous mode %s', 'on' if self.mode.is_set() else 'off')
        self.refresh_tray()

    def _tooltip(self):
        if not self.ready.is_set():
            return 'Перевод: загрузка моделей…'
        return 'Перевод: ' + ('включён' if self.mode.is_set() else 'выключен') + f" ({display_hotkey(self.cfg['hotkey'])})"

    def refresh_tray(self):
        if not self.icon:
            return
        on = self.mode.is_set()
        if on not in self._images:
            self._images[on] = make_icon(on)
        try:
            self.icon.icon = self._images[on]
            self.icon.title = self._tooltip()
            self.icon.update_menu()
        except Exception:
            log.exception('tray refresh failed')

    # -- tray
    def build_tray(self):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: f"Горячая клавиша: {display_hotkey(self.cfg['hotkey'])}…",
                             lambda icon, item: self.cmdq.put(('hotkey',))),
            pystray.MenuItem('Выход', lambda icon, item: self.cmdq.put(('quit',))),
        )
        self._images[False] = make_icon(False)
        self.icon = pystray.Icon('lookup_tray', self._images[False], self._tooltip(), menu)

    # -- models load in the background so the icon appears at once
    def load_models(self):
        try:
            t = time.perf_counter()
            self.ocr = lc.Ocr()
            import numpy as np
            self.ocr.pick(np.zeros((self.cfg['region_h'], self.cfg['region_w'], 3), np.uint8), 10, 10)
            mdir = self.cfg['model_dir']
            mdir = mdir if os.path.isabs(mdir) else os.path.join(HERE, mdir)
            self.translate = lc.make_translator(mdir, self.cfg['beam'], self.cfg['threads'], self.cfg['device'])
            self.translate.word('warm')
            log.info('models ready in %.1f s', time.perf_counter() - t)
            self.ready.set()
            self.refresh_tray()
        except Exception as e:
            log.exception('model loading failed')
            self.cmdq.put(('error', f'Не удалось загрузить модели:\n{e}'))

    # -- Tk main thread
    def poll(self):
        try:
            while True:
                cmd = self.cmdq.get_nowait()
                if cmd[0] == 'quit':
                    self.shutdown()
                    return
                if cmd[0] == 'hotkey':
                    self.open_dialog()
                elif cmd[0] == 'captured':
                    self.on_captured(cmd[1])
                elif cmd[0] == 'error':
                    self.show_error(cmd[1])
        except queue.Empty:
            pass
        except Exception:
            log.exception('poll error')
        try:
            self.check_clipboard()
        except Exception:
            log.exception('clipboard check failed')
        self._poll_n += 1
        if self._poll_n % 10 == 0:      # about once a second
            try:
                self.reload_settings()
            except Exception:
                log.exception('settings reload failed')
        self.card.root.after(100, self.poll)

    # -- clipboard mode: a copied English phrase is translated into a card at the cursor
    def _clip_text(self):
        return self.card.root.clipboard_get()

    def check_clipboard(self):
        seq = clip_sequence()
        if not (self.mode.is_set() and self.cfg['clipboard'] and self.ready.is_set()):
            self.clip_seq = seq     # copies made while the mode is off never pop up later
            return
        if seq == self.clip_seq:
            return
        if clip_is_private():
            self.clip_seq = seq
            log.info('clipboard: skipped (marked private by the source app)')
            return
        try:
            text = self._clip_text()
        except Exception:           # clipboard busy or not text: retry a few times, then give up on this copy
            self.clip_fails += 1
            if self.clip_fails > 5:
                self.clip_seq, self.clip_fails = seq, 0
            return
        self.clip_seq, self.clip_fails = seq, 0
        ok, why = lc.phrase_ok(text, self.cfg['clip_min_words'], self.cfg['clip_max_chars'])
        if not ok:
            log.info('clipboard: skipped (%s)', why)
            return
        threading.Thread(target=self.translate_phrase, args=(' '.join(text.split()),), daemon=True).start()

    def translate_phrase(self, text):
        try:
            t0 = time.perf_counter()
            tr = self.translate.line(text)
            ms = (time.perf_counter() - t0) * 1000
            if not tr or not self.mode.is_set():
                return
            if self.mouse is None:
                from pynput import mouse
                self.mouse = mouse.Controller()
            pos = tuple(self.mouse.position)
            self.show(self.next_seq(), tr, '', pos, kind='phrase')
            msg = f'clipboard phrase chars={len(text)} translate={ms:.0f}ms'
            if self.cfg['verbose']:
                msg += f' | {text!r} -> {tr!r}'
            log.info(msg)
        except Exception:
            log.exception('phrase translation failed')

    def reload_settings(self):
        """Pick up hand edits of settings.ini. A half-written file is skipped until the next save."""
        m = st.mtime()
        if m == self.settings_mtime:
            return
        self.settings_mtime = m
        new, warns = st.load()
        for w in warns:
            log.warning('settings: %s', w)
        if any(w.startswith('файл настроек не разобран') for w in warns):
            return
        changed = {k for k in new if new[k] != self.cfg.get(k)}
        if not changed:
            return
        self.cfg.update(new)
        if 'hotkey' in changed:
            self.hotkeys.set(new['hotkey'])
        if changed & st.STYLE_KEYS:
            self.card.apply_style()
        if changed & st.RESTART_KEYS:
            log.info('restart needed for: %s', ', '.join(sorted(changed & st.RESTART_KEYS)))
        log.info('settings reloaded: %s', ', '.join(sorted(changed)))
        self.refresh_tray()

    def show_error(self, text):
        from tkinter import messagebox
        messagebox.showerror('Перевод слова', text, parent=self.card.root)

    def shutdown(self):
        self.stop.set()
        self.mode.clear()
        try:
            if self.icon:
                self.icon.stop()
        except Exception:
            pass
        with self.lock:
            self.state['quit'] = True

    def open_dialog(self):
        import tkinter as tk
        if self.dialog is not None:
            self.dialog.lift()
            return
        top = self.dialog = tk.Toplevel(self.card.root)
        top.title('Горячая клавиша')
        top.resizable(False, False)
        top.attributes('-topmost', True)
        tk.Label(top, justify='left', padx=16, pady=10, text=(
            f"Сейчас: {display_hotkey(self.cfg['hotkey'])}\n\n"
            "Нажми новое сочетание: модификатор (Ctrl, Alt, Shift, Win) + клавиша\n"
            "или одну из клавиш F1 – F24.  Esc: отмена.")).pack()
        self.status_label = tk.Label(top, text=' ', fg='#b00020', padx=16)
        self.status_label.pack(pady=(0, 10))
        top.protocol('WM_DELETE_WINDOW', self.close_dialog)
        self.hotkeys.capturing = True
        top.update_idletasks()
        top.lift()
        top.focus_force()

    def close_dialog(self):
        self.hotkeys.capturing = False
        if self.dialog is not None:
            self.dialog.destroy()
            self.dialog = None

    def on_captured(self, combo):
        if self.dialog is None:
            return
        if combo is None:
            self.close_dialog()
            return
        mods, key = combo
        if not valid_hotkey(mods, key):
            self.status_label.config(text='Нужен модификатор (Ctrl, Alt, Shift, Win) или клавиша F1 – F24')
            return
        hk = format_hotkey(mods, key)
        self.cfg['hotkey'] = hk
        st.save(self.cfg)
        self.settings_mtime = st.mtime()
        self.hotkeys.set(hk)
        log.info('hotkey set to %s', hk)
        self.close_dialog()
        self.refresh_tray()

    # -- run
    def run(self):
        from pynput import keyboard
        self.card = lk.Card(self.state, self.lock, self.dpi, self.cfg)
        self.build_tray()
        self.icon.run_detached()
        kl = keyboard.Listener(on_press=self.hotkeys.press, on_release=self.hotkeys.release)
        kl.start()
        threading.Thread(target=self.load_models, daemon=True).start()
        threading.Thread(target=run_worker, args=(self,), daemon=True).start()
        self.card.root.after(100, self.poll)
        log.info('started, hotkey %s, card hidden from capture: %s', self.cfg['hotkey'], self.card.affinity_ok)
        try:
            self.card.run()
        finally:
            self.stop.set()
            kl.stop()
            try:
                self.icon.stop()
            except Exception:
                pass
            log.info('stopped')


def single_instance() -> bool:
    if sys.platform != 'win32':
        return True
    import ctypes
    ctypes.windll.kernel32.CreateMutexW(None, False, 'Local\\LookupTrayTranslator')
    return ctypes.windll.kernel32.GetLastError() != 183   # ERROR_ALREADY_EXISTS


def setup_logging():
    h = RotatingFileHandler(LOG_PATH, maxBytes=500_000, backupCount=1, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def main():
    setup_logging()
    if not single_instance():
        log.info('already running, exit')
        return
    cfg, warns = st.load()
    for w in warns:
        log.warning('settings: %s', w)
    try:
        st.ensure_file(cfg)      # first start: write settings.ini with comments
    except OSError:
        log.exception('cannot write settings.ini')
    App(cfg, lk.set_dpi_aware()).run()


if __name__ == '__main__':
    main()
