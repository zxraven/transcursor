"""Tray app: translates English words under the cursor, copied phrases, and selected screen regions.

A tray icon is the whole UI. Gray dot = continuous mode off, green dot = on.
Menu: region capture, hotkey settings, Exit. Everything else is in settings.ini next to the app.
Start it with lookup_tray.pyw (no console window). Logs: lookup_tray.log (timings and errors, no screen text).
"""
from __future__ import annotations

import logging
import math
import os
import queue
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import app_settings as st
import lookup as lk
import lookup_core as lc
import settings_ui as sui

HERE = lc.app_dir()
LOG_PATH = os.path.join(HERE, 'lookup_tray.log')
DEFAULTS = st.DEFAULTS

log = logging.getLogger('lookup_tray')
_MUTEX_HANDLE = None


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
    """Global key listener callbacks: fires named bindings or reports a combination while capturing."""

    def __init__(self, hotkey: str, on_toggle, on_capture,
                 region_hotkey: str | None = None, on_region=None,
                 reticle_hotkey: str | None = None, on_reticle=None):
        self.mods, self.key = parse_hotkey(hotkey)
        self.bindings: dict[str, tuple[frozenset[str], str, object]] = {
            'hotkey': (self.mods, self.key, on_toggle),
        }
        if region_hotkey and on_region is not None:
            rm, rk = parse_hotkey(region_hotkey)
            self.bindings['region_hotkey'] = (rm, rk, on_region)
        if reticle_hotkey and on_reticle is not None:
            gm, gk = parse_hotkey(reticle_hotkey)
            self.bindings['reticle_hotkey'] = (gm, gk, on_reticle)
        self.held: set[str] = set()
        self.down_keys: set[str] = set()
        self.capturing = False
        self.on_toggle = on_toggle
        self.on_capture = on_capture

    def set(self, hotkey: str, name: str = 'hotkey'):
        mods, key = parse_hotkey(hotkey)
        if name == 'hotkey':
            self.mods, self.key = mods, key
        if name in self.bindings:
            self.bindings[name] = (mods, key, self.bindings[name][2])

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
        if k in self.down_keys:
            return
        held_now = frozenset(self.held)
        for _name, (mods, bkey, cb) in self.bindings.items():
            if k == bkey and held_now == mods:
                self.down_keys.add(k)    # auto-repeat of a held key must not trigger again
                cb()
                return

    def release(self, key):
        m = mod_of(key)
        if m:
            self.held.discard(m)
        else:
            k = key_id(key)
            if k:
                self.down_keys.discard(k)


# ------------------------------------------------------------------ tray icon

_ICON_COLORS = {
    'off': (140, 146, 153, 255),      # gray: ready, continuous mode off
    'on': (46, 204, 85, 255),         # green: ready, continuous mode on
    'loading': (240, 196, 25, 255),   # yellow: loading OCR / NMT models
    'error': (224, 68, 68, 255),      # red: model loading failed
}


def make_icon(state: bool | str):
    """A dot: yellow while loading, gray when off, green when on, red on load error."""
    from PIL import Image, ImageDraw
    key = ('on' if state else 'off') if isinstance(state, bool) else state
    color = _ICON_COLORS.get(key, _ICON_COLORS['off'])
    S = 256
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((22, 22, S - 22, S - 22), fill=(236, 238, 240, 255))      # light outer ring
    d.ellipse((38, 38, S - 38, S - 38), fill=(24, 27, 31, 255))         # dark ring
    d.ellipse((56, 56, S - 56, S - 56), fill=color)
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


def normalize_phrase(text: str) -> str:
    """Clean whitespace while preserving paragraph breaks for multi-paragraph clipboard phrases."""
    lines = [' '.join(ln.split()) for ln in re.split(r'\r?\n+', text.strip())]
    return '\n'.join(ln for ln in lines if ln)


# ------------------------------------------------------------------ worker

def run_worker(app, get_pos=None, grab=None, sleep=time.sleep):
    """Continuous mode: when the cursor rests on a new spot, grab a crop, OCR, translate, publish to the card.
    Also watches mouse movement to auto-close phrase/region cards even when continuous mode is off."""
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

            # Pause word lookups while the fullscreen region selector is active
            if app.busy_overlay.is_set():
                lookup_pos = shown_pos = None
                sleep(0.05)
                continue

            # Phrase / region card: closes on mouse move regardless of whether continuous mode is on
            ph = app.phrase_pos()
            if ph:
                if math.hypot(pos[0] - ph[0], pos[1] - ph[1]) > cfg['phrase_close_px']:
                    app.hide()
                    lookup_pos = shown_pos = None
                sleep(0.025)
                continue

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
            moved = lookup_pos is None or math.hypot(pos[0] - lookup_pos[0], pos[1] - lookup_pos[1]) > 6
            if shown_pos and math.hypot(pos[0] - shown_pos[0], pos[1] - shown_pos[1]) > 40:
                app.hide()           # the card would point at a word the cursor has left
                shown_pos = None
            if forced or (moved and now - last_move >= cfg['dwell']):
                lookup_pos = pos
                pgen = app.phrase_gen()
                t0 = time.perf_counter()
                img, left, top = grab(pos[0], pos[1])
                t1 = time.perf_counter()
                res = lc.lookup(app.ocr, app.translate, img, pos[0] - left, pos[1] - top,
                                context=cfg['context'], variants=cfg['variants'],
                                align=cfg['bold_in_context'])
                if app.phrase_pos() or app.phrase_gen() != pgen or app.busy_overlay.is_set():
                    pass        # a phrase/region translation started or appeared while we worked: it wins
                elif res.hit:
                    app.show(app.next_seq(), res.word_ru, res.line_ru, pos, aligned=res.aligned)
                    shown_pos = pos
                else:
                    app.hide()
                    shown_pos = None
                msg = (f"lookup found={bool(res.hit)} grab={(t1 - t0) * 1000:.0f}ms "
                       f"ocr={res.ms_ocr:.0f}ms translate={res.ms_tr:.0f}ms")
                if cfg['verbose'] and res.hit:
                    msg += f" | {res.hit.word!r} -> {res.word_ru!r} / {res.line_ru!r}"
                    if res.aligned:
                        msg += f" [align={res.aligned}]"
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
        self.load_error = False
        self.busy_overlay = threading.Event()
        self.cmdq: queue.Queue = queue.Queue()
        self.ocr = None
        self.translate = None
        self.icon = None
        self.card = None
        self.reticle = None
        self.dialog = None
        self.dialog_key = 'hotkey'
        self.settings_dialog = None
        self.selector = None
        self.status_label = None
        self.hotkeys = Hotkeys(
            cfg['hotkey'],
            self.toggle,
            lambda combo: self.cmdq.put(('captured', combo)),
            region_hotkey=cfg.get('region_hotkey', DEFAULTS['region_hotkey']),
            on_region=lambda: self.cmdq.put(('region',)),
            reticle_hotkey=cfg.get('reticle_hotkey', DEFAULTS['reticle_hotkey']),
            on_reticle=lambda: self.cmdq.put(('toggle_reticle',)),
        )
        self._images = {}
        self.settings_mtime = st.mtime()
        self._poll_n = 0
        self._seq = 0
        self._phrase_gen = 0
        self.clip_seq = clip_sequence()
        self.clip_fails = 0
        self.mouse = None

    # -- card state (called from worker / phrase / region threads)
    def show(self, seq, tr, ctx, pos, kind='word', aligned=None):
        with self.lock:
            self.state.update(visible=True, seq=seq, tr=tr, ctx=ctx, pos=pos, kind=kind,
                              aligned=list(aligned) if aligned else [])

    def next_seq(self):
        with self.lock:
            self._seq += 1
            return self._seq

    def bump_phrase_gen(self):
        with self.lock:
            self._phrase_gen += 1
            return self._phrase_gen

    def phrase_gen(self):
        with self.lock:
            return self._phrase_gen

    def phrase_pos(self):
        """Position of the visible phrase/region card, or None."""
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

    def _icon_state(self) -> str:
        if self.load_error:
            return 'error'
        if not self.ready.is_set():
            return 'loading'
        return 'on' if self.mode.is_set() else 'off'

    def _tooltip(self):
        if self.load_error:
            return 'Перевод: ошибка загрузки моделей'
        if not self.ready.is_set():
            return 'Перевод: загрузка моделей…'
        return 'Перевод: ' + ('включён' if self.mode.is_set() else 'выключен') + f" ({display_hotkey(self.cfg['hotkey'])})"

    def refresh_tray(self):
        if not self.icon:
            return
        state = self._icon_state()
        if state not in self._images:
            self._images[state] = make_icon(state)
        try:
            self.icon.icon = self._images[state]
            self.icon.title = self._tooltip()
            self.icon.update_menu()
        except Exception:
            log.exception('tray refresh failed')

    # -- tray
    def build_tray(self):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: f"Перевести область ({display_hotkey(self.cfg['region_hotkey'])})",
                             lambda icon, item: self.cmdq.put(('region',))),
            pystray.MenuItem('Настройки…', lambda icon, item: self.cmdq.put(('settings',))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem('Выход', lambda icon, item: self.cmdq.put(('quit',))),
        )
        init_state = self._icon_state()
        self._images[init_state] = make_icon(init_state)
        self.icon = pystray.Icon('Transcursor', self._images[init_state], self._tooltip(), menu)

    # -- models load in the background so the icon appears at once
    def load_models(self):
        try:
            t = time.perf_counter()
            self.ocr = lc.Ocr(threads=self.cfg['threads'])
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
            self.load_error = True
            self.refresh_tray()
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
                    key_name = cmd[1] if len(cmd) > 1 else 'hotkey'
                    self.open_dialog(key_name)
                elif cmd[0] == 'settings':
                    self.open_settings()
                elif cmd[0] == 'toggle_reticle':
                    self.toggle_reticle()
                elif cmd[0] == 'region':
                    self.open_region_selector()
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

    # -- screen region selector ("рамка по экрану")
    def open_region_selector(self):
        if not self.ready.is_set() or self.selector is not None or self.dialog is not None or self.settings_dialog is not None:
            return
        self.busy_overlay.set()
        self.hide()
        self.selector = lk.RegionSelector(self.card.root, self._on_region_selected, self._on_region_cancelled)

    def _on_region_cancelled(self):
        self.selector = None
        self.busy_overlay.clear()

    def _on_region_selected(self, rect, end_pos):
        self.selector = None
        self.busy_overlay.clear()
        gen = self.bump_phrase_gen()
        threading.Thread(target=self.translate_region, args=(rect, end_pos, gen), daemon=True).start()

    def translate_region(self, rect, end_pos, gen):
        try:
            import mss
            t0 = time.perf_counter()
            with mss.mss() as sct:
                img = lk.grab_rect(sct, *rect)
            t1 = time.perf_counter()
            if img is None:
                return
            text = self.ocr.read_region(img)
            t2 = time.perf_counter()
            if not text:
                log.info('region: no text found (rect=%s ocr=%.0fms)', rect, (t2 - t1) * 1000)
                return
            tr = self.translate.line(text)
            t3 = time.perf_counter()
            if not tr or self.phrase_gen() != gen:
                return
            if self.mouse is None:
                from pynput import mouse
                self.mouse = mouse.Controller()
            try:
                pos = tuple(self.mouse.position)
            except Exception:
                pos = end_pos
            self.show(self.next_seq(), tr, '', pos, kind='phrase')
            msg = (f'region rect={rect[2]}x{rect[3]} chars={len(text)} '
                   f'grab={(t1 - t0) * 1000:.0f}ms ocr={(t2 - t1) * 1000:.0f}ms translate={(t3 - t2) * 1000:.0f}ms')
            if self.cfg['verbose']:
                msg += f' | {text!r} -> {tr!r}'
            log.info(msg)
        except Exception:
            log.exception('region translation failed')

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
        gen = self.bump_phrase_gen()
        cleaned = normalize_phrase(text)
        threading.Thread(target=self.translate_phrase, args=(cleaned, gen), daemon=True).start()

    def translate_phrase(self, text, gen=None):
        try:
            t0 = time.perf_counter()
            tr = self.translate.line(text)
            ms = (time.perf_counter() - t0) * 1000
            if not tr or not self.mode.is_set():
                return
            if gen is not None and self.phrase_gen() != gen:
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
            self.hotkeys.set(new['hotkey'], 'hotkey')
        if 'region_hotkey' in changed:
            self.hotkeys.set(new['region_hotkey'], 'region_hotkey')
        if 'reticle_hotkey' in changed:
            self.hotkeys.set(new['reticle_hotkey'], 'reticle_hotkey')
        if changed & st.STYLE_KEYS:
            self.card.apply_style()
            if self.reticle is not None:
                self.reticle.apply_style()
        if changed & st.RESTART_KEYS:
            log.info('restart needed for: %s', ', '.join(sorted(changed & st.RESTART_KEYS)))
        log.info('settings reloaded: %s', ', '.join(sorted(changed)))
        self.refresh_tray()

    def toggle_reticle(self):
        new_val = not bool(self.cfg.get('reticle', True))
        self.cfg['reticle'] = new_val
        try:
            st.save(self.cfg)
            self.settings_mtime = st.mtime()
        except OSError:
            log.exception('cannot save settings.ini after reticle toggle')
        if self.settings_dialog is not None and 'reticle' in self.settings_dialog.vars:
            self.settings_dialog.vars['reticle'].set(new_val)
        log.info('reticle %s', 'on' if new_val else 'off')

    def apply_new_settings(self, new: dict) -> set[str]:
        """Persist settings from the UI dialog and apply live changes immediately. Returns changed restart-only keys."""
        changed = {k for k in new if new[k] != self.cfg.get(k)}
        self.cfg.update(new)
        st.save(self.cfg)
        self.settings_mtime = st.mtime()
        if 'hotkey' in changed:
            self.hotkeys.set(new['hotkey'], 'hotkey')
        if 'region_hotkey' in changed:
            self.hotkeys.set(new['region_hotkey'], 'region_hotkey')
        if 'reticle_hotkey' in changed:
            self.hotkeys.set(new['reticle_hotkey'], 'reticle_hotkey')
        if changed & st.STYLE_KEYS:
            if self.card is not None:
                self.card.apply_style()
            if self.reticle is not None:
                self.reticle.apply_style()
        if changed:
            log.info('settings saved via UI: %s', ', '.join(sorted(changed)))
        self.refresh_tray()
        return changed & st.RESTART_KEYS

    def open_settings(self):
        if self.settings_dialog is not None:
            self.settings_dialog.top.lift()
            self.settings_dialog.top.focus_force()
            return
        self.settings_dialog = sui.SettingsDialog(
            self.card.root,
            self,
            display_hotkey,
            format_hotkey,
            valid_hotkey,
            on_close=self._on_settings_closed,
        )

    def _on_settings_closed(self):
        self.settings_dialog = None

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

    def open_dialog(self, key_name: str = 'hotkey'):
        import tkinter as tk
        if self.dialog is not None:
            self.dialog.lift()
            return
        self.dialog_key = key_name
        title = 'Горячая клавиша' if key_name == 'hotkey' else 'Клавиша перевода области'
        top = self.dialog = tk.Toplevel(self.card.root)
        top.title(title)
        top.resizable(False, False)
        top.attributes('-topmost', True)
        tk.Label(top, justify='left', padx=16, pady=10, text=(
            f"Сейчас: {display_hotkey(self.cfg[key_name])}\n\n"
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
        if self.settings_dialog is not None:
            self.settings_dialog.on_captured(combo)
            return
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
        key_name = self.dialog_key
        other = 'region_hotkey' if key_name == 'hotkey' else 'hotkey'
        if hk == self.cfg.get(other):
            self.status_label.config(text='Это сочетание уже занято другой функцией')
            return
        self.cfg[key_name] = hk
        st.save(self.cfg)
        self.settings_mtime = st.mtime()
        self.hotkeys.set(hk, key_name)
        log.info('%s set to %s', key_name, hk)
        self.close_dialog()
        self.refresh_tray()

    def _reticle_active(self) -> bool:
        return (
            self.ready.is_set()
            and self.mode.is_set()
            and not self.busy_overlay.is_set()
            and self.phrase_pos() is None
        )

    # -- run
    def run(self):
        from pynput import keyboard
        self.card = lk.Card(self.state, self.lock, self.dpi, self.cfg)
        self.reticle = lk.Reticle(self.card.root, self.cfg, self._reticle_active)
        try:
            from PIL import ImageTk
            self._tk_icon = ImageTk.PhotoImage(make_icon('on'), master=self.card.root)
            self.card.root.iconphoto(True, self._tk_icon)
        except Exception:
            pass
        self.build_tray()
        self.icon.run_detached()
        kl = keyboard.Listener(on_press=self.hotkeys.press, on_release=self.hotkeys.release)
        kl.start()
        threading.Thread(target=self.load_models, daemon=True).start()
        threading.Thread(target=run_worker, args=(self,), daemon=True).start()
        self.card.root.after(100, self.poll)
        log.info('started, hotkey %s, region %s, card hidden from capture: %s',
                 self.cfg['hotkey'], self.cfg['region_hotkey'], self.card.affinity_ok)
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


def set_app_id():
    if sys.platform != 'win32':
        return
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('Transcursor.App')
    except Exception:
        pass


def single_instance() -> bool:
    global _MUTEX_HANDLE
    if sys.platform != 'win32':
        return True
    import ctypes
    _MUTEX_HANDLE = ctypes.windll.kernel32.CreateMutexW(None, False, 'Local\\LookupTrayTranslator')
    return ctypes.windll.kernel32.GetLastError() != 183   # ERROR_ALREADY_EXISTS


def setup_logging():
    if log.handlers:
        return
    h = RotatingFileHandler(LOG_PATH, maxBytes=500_000, backupCount=1, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def _self_check(cfg: dict) -> int:
    """Headless smoke test (used to verify PyInstaller builds): loads OCR + translator, runs one lookup."""
    import numpy as np
    t0 = time.perf_counter()
    ocr = lc.Ocr(threads=cfg['threads'])
    ocr.pick(np.zeros((cfg['region_h'], cfg['region_w'], 3), np.uint8), 10, 10)
    mdir = cfg['model_dir']
    mdir = mdir if os.path.isabs(mdir) else os.path.join(HERE, mdir)
    if os.path.exists(os.path.join(mdir, 'model.bin')):
        tr = lc.make_translator(mdir, cfg['beam'], cfg['threads'], cfg['device'])
        out = tr.line('Hello world. How are you?')
        log.info('self-check ok in %.1fs: %r', time.perf_counter() - t0, out)
    else:
        log.info('self-check ok (OCR only, no model at %s) in %.1fs', mdir, time.perf_counter() - t0)
    return 0


def main():
    setup_logging()
    set_app_id()
    if '--check' in sys.argv:
        cfg, _ = st.load()
        raise SystemExit(_self_check(cfg))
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
