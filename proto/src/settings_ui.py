"""User-friendly tabbed Settings window for Transcursor (covers every option in settings.ini).

Uses standard Tkinter/ttk so it adds zero external dependencies and works identically in PyInstaller builds.
"""
from __future__ import annotations

import os
import sys

import app_settings as st
import lookup_core as lc

LABELS = {
    'hotkey': 'Горячая клавиша (вкл/выкл)',
    'region_hotkey': 'Клавиша выделения области',
    'reticle_hotkey': 'Клавиша вкл/выкл прицела',
    'variants': 'Вариантов перевода слова (1–5)',
    'context': 'Показывать вторую строку с контекстом',
    'clipboard': 'Переводить скопированный текст (Ctrl+C)',
    'clip_min_words': 'Минимум слов в буфере',
    'clip_max_chars': 'Максимум символов в буфере',
    'font': 'Шрифт',
    'font_size': 'Размер шрифта (pt)',
    'background': 'Цвет фона',
    'text_color': 'Цвет текста',
    'padding_x': 'Горизонтальный отступ (px)',
    'padding_y': 'Вертикальный отступ (px)',
    'card_max_width': 'Макс. ширина карточки слова (px)',
    'phrase_max_width': 'Макс. ширина карточки фразы (px)',
    'bold_word': 'Полужирный перевод слова (строка 1)',
    'bold_in_context': 'Полужирное выделение слова в контексте (строка 2)',
    'reticle': 'Показывать прицел области захвата (уголки)',
    'reticle_width': 'Длина уголков прицела (px)',
    'reticle_height': 'Высота уголков прицела (px)',
    'reticle_thickness': 'Толщина линий прицела (px)',
    'reticle_opacity': 'Непрозрачность прицела (%)',
    'reticle_color': 'Цвет прицела',
    'dwell': 'Задержка наведения курсора (сек)',
    'phrase_close_px': 'Закрытие карточки фразы при сдвиге мыши (px)',
    'region_w': 'Ширина области OCR вокруг курсора (px)',
    'region_h': 'Высота области OCR вокруг курсора (px)',
    'verbose': 'Записывать слова и переводы в лог (verbose)',
    'device': 'Устройство вычислений',
    'model_dir': 'Папка модели перевода',
    'beam': 'Ширина луча (beam)',
    'threads': 'Потоки CPU (OCR и перевод)',
}


def validate_form(raw_values: dict) -> tuple[dict | None, str]:
    """Validate raw UI values against app_settings.SPEC -> (cfg, '') or (None, error_message)."""
    out: dict = {}
    for spec in st.SPEC:
        val = raw_values.get(spec.key, spec.default)
        raw = st._fmt(val)
        try:
            out[spec.key] = st.coerce(spec, raw)
        except ValueError as e:
            label = LABELS.get(spec.key, spec.key)
            return None, f'{label}: {e}'
    hks = [out.get('hotkey'), out.get('region_hotkey'), out.get('reticle_hotkey')]
    if len(set(hks)) < len(hks):
        return None, 'Горячие клавиши разных функций не могут совпадать'
    return out, ''


class SettingsDialog:
    """Tabbed settings dialog running on the Tk main thread."""

    def __init__(self, parent, app, display_hotkey_fn, format_hotkey_fn, valid_hotkey_fn, on_close):
        import tkinter as tk
        from tkinter import colorchooser, filedialog, font as tkfont, messagebox, ttk

        self.tk = tk
        self.ttk = ttk
        self.tkfont = tkfont
        self.colorchooser = colorchooser
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.app = app
        self.display_hotkey = display_hotkey_fn
        self.format_hotkey = format_hotkey_fn
        self.valid_hotkey = valid_hotkey_fn
        self.on_close = on_close

        self.vars: dict[str, tk.Variable] = {}
        self.hotkey_labels: dict[str, tk.StringVar] = {}
        self.hotkey_btns: dict[str, ttk.Button] = {}
        self.swatches: dict[str, tk.Label] = {}
        self.capturing_key: str | None = None

        top = self.top = tk.Toplevel(parent)
        top.title('Transcursor — Настройки')
        top.resizable(False, False)
        top.attributes('-topmost', True)
        top.protocol('WM_DELETE_WINDOW', self.close)

        style = ttk.Style(top)
        for theme in ('vista', 'xpnative', 'clam'):
            if theme in style.theme_names():
                try:
                    style.theme_use(theme)
                    break
                except Exception:
                    pass

        self._load_vars(app.cfg)

        outer = ttk.Frame(top, padding=(12, 10, 12, 10))
        outer.pack(fill='both', expand=True)

        nb = ttk.Notebook(outer)
        nb.pack(fill='both', expand=True)

        tab_gen = ttk.Frame(nb, padding=12)
        tab_app = ttk.Frame(nb, padding=12)
        tab_adv = ttk.Frame(nb, padding=12)
        nb.add(tab_gen, text='Основные')
        nb.add(tab_app, text='Внешний вид')
        nb.add(tab_adv, text='Дополнительно')

        self._build_general(tab_gen)
        self._build_appearance(tab_app)
        self._build_advanced(tab_adv)

        self.status_var = tk.StringVar(value='')
        self.status_lbl = tk.Label(outer, textvariable=self.status_var, fg='#b00020', anchor='w', justify='left')
        self.status_lbl.pack(fill='x', pady=(8, 4))

        btns = ttk.Frame(outer)
        btns.pack(fill='x', pady=(2, 0))
        ttk.Button(btns, text='По умолчанию', command=self._reset_defaults).pack(side='left')
        ttk.Button(btns, text='Открыть settings.ini', command=self._open_ini).pack(side='left', padx=(6, 0))
        ttk.Button(btns, text='Отмена', command=self.close).pack(side='right')
        ttk.Button(btns, text='Применить', command=lambda: self._save(close_after=False)).pack(side='right', padx=(0, 6))
        ttk.Button(btns, text='Сохранить', command=lambda: self._save(close_after=True)).pack(side='right', padx=(0, 6))

        self._update_preview()
        top.update_idletasks()
        # Center on screen
        sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
        ww, wh = top.winfo_reqwidth(), top.winfo_reqheight()
        top.geometry(f'+{max(0, (sw - ww) // 2)}+{max(0, (sh - wh) // 2)}')
        top.lift()
        top.focus_force()

    def _load_vars(self, cfg: dict):
        tk = self.tk
        for spec in st.SPEC:
            val = cfg.get(spec.key, spec.default)
            if spec.key not in self.vars:
                if spec.kind == 'bool':
                    self.vars[spec.key] = tk.BooleanVar(master=self.top, value=bool(val))
                else:
                    self.vars[spec.key] = tk.StringVar(master=self.top, value=str(val))
            else:
                self.vars[spec.key].set(bool(val) if spec.kind == 'bool' else str(val))
        for hk_key in ('hotkey', 'region_hotkey', 'reticle_hotkey'):
            disp = self.display_hotkey(str(self.vars[hk_key].get()))
            if hk_key not in self.hotkey_labels:
                self.hotkey_labels[hk_key] = tk.StringVar(master=self.top, value=disp)
            else:
                self.hotkey_labels[hk_key].set(disp)

    def _build_general(self, f):
        ttk = self.ttk
        f.columnconfigure(1, weight=1)
        row = 0

        for hk_key in ('hotkey', 'region_hotkey', 'reticle_hotkey'):
            ttk.Label(f, text=LABELS[hk_key] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
            box = ttk.Frame(f)
            box.grid(row=row, column=1, sticky='ew', pady=4)
            ttk.Entry(box, textvariable=self.hotkey_labels[hk_key], state='readonly', width=22).pack(side='left')
            btn = ttk.Button(box, text='Назначить…', width=14, command=lambda k=hk_key: self._start_capture(k))
            btn.pack(side='left', padx=(6, 0))
            self.hotkey_btns[hk_key] = btn
            row += 1

        ttk.Separator(f, orient='horizontal').grid(row=row, column=0, columnspan=2, sticky='ew', pady=8)
        row += 1

        ttk.Label(f, text=LABELS['variants'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=1, to=5, width=8, textvariable=self.vars['variants']).grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Checkbutton(f, text=LABELS['context'], variable=self.vars['context']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=4)
        row += 1

        ttk.Separator(f, orient='horizontal').grid(row=row, column=0, columnspan=2, sticky='ew', pady=8)
        row += 1

        ttk.Checkbutton(f, text=LABELS['clipboard'], variable=self.vars['clipboard']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['clip_min_words'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=1, to=50, width=8, textvariable=self.vars['clip_min_words']).grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['clip_max_chars'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=20, to=5000, increment=50, width=8, textvariable=self.vars['clip_max_chars']).grid(
            row=row, column=1, sticky='w', pady=4)

    def _build_appearance(self, f):
        tk, ttk = self.tk, self.ttk
        f.columnconfigure(1, weight=1)
        row = 0

        try:
            fonts = sorted(set(self.tkfont.families(self.top)), key=str.lower)
        except Exception:
            fonts = ['Tahoma', 'Segoe UI', 'Arial', 'Calibri', 'Consolas']

        ttk.Label(f, text=LABELS['font'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        cb = ttk.Combobox(f, textvariable=self.vars['font'], values=fonts, width=26)
        cb.grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['font_size'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=6, to=48, width=8, textvariable=self.vars['font_size']).grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        for ckey in ('background', 'text_color'):
            ttk.Label(f, text=LABELS[ckey] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
            box = ttk.Frame(f)
            box.grid(row=row, column=1, sticky='w', pady=4)
            sw = tk.Label(box, width=3, relief='solid', bd=1, bg=self._safe_color(self.vars[ckey].get()))
            sw.pack(side='left')
            self.swatches[ckey] = sw
            ttk.Entry(box, textvariable=self.vars[ckey], width=10).pack(side='left', padx=(6, 6))
            ttk.Button(box, text='Выбрать…', command=lambda k=ckey: self._pick_color(k)).pack(side='left')
            row += 1

        ttk.Label(f, text='Отступы X / Y (px):').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        pbox = ttk.Frame(f)
        pbox.grid(row=row, column=1, sticky='w', pady=4)
        ttk.Spinbox(pbox, from_=0, to=40, width=6, textvariable=self.vars['padding_x']).pack(side='left')
        ttk.Label(pbox, text=' / ').pack(side='left')
        ttk.Spinbox(pbox, from_=0, to=40, width=6, textvariable=self.vars['padding_y']).pack(side='left')
        row += 1

        ttk.Label(f, text='Макс. ширина карточки (слово / фраза, px):').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        wbox = ttk.Frame(f)
        wbox.grid(row=row, column=1, sticky='w', pady=4)
        ttk.Spinbox(wbox, from_=180, to=1400, increment=20, width=6, textvariable=self.vars['card_max_width']).pack(side='left')
        ttk.Label(wbox, text=' / ').pack(side='left')
        ttk.Spinbox(wbox, from_=220, to=1600, increment=20, width=6, textvariable=self.vars['phrase_max_width']).pack(side='left')
        row += 1

        ttk.Checkbutton(f, text=LABELS['bold_word'], variable=self.vars['bold_word']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=3)
        row += 1

        ttk.Checkbutton(f, text=LABELS['bold_in_context'], variable=self.vars['bold_in_context']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=3)
        row += 1

        ttk.Separator(f, orient='horizontal').grid(row=row, column=0, columnspan=2, sticky='ew', pady=6)
        row += 1

        ttk.Checkbutton(f, text=LABELS['reticle'], variable=self.vars['reticle']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=3)
        row += 1

        ttk.Label(f, text='Уголки (длина / высота / толщина, px):').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        rsbox = ttk.Frame(f)
        rsbox.grid(row=row, column=1, sticky='w', pady=4)
        ttk.Spinbox(rsbox, from_=2, to=60, width=5, textvariable=self.vars['reticle_width']).pack(side='left')
        ttk.Label(rsbox, text=' × ').pack(side='left')
        ttk.Spinbox(rsbox, from_=2, to=60, width=5, textvariable=self.vars['reticle_height']).pack(side='left')
        ttk.Label(rsbox, text='  толщ. ').pack(side='left')
        ttk.Spinbox(rsbox, from_=1, to=10, width=4, textvariable=self.vars['reticle_thickness']).pack(side='left')
        row += 1

        ttk.Label(f, text=LABELS['reticle_opacity'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=5, to=100, increment=5, width=8, textvariable=self.vars['reticle_opacity']).grid(
            row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['reticle_color'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        rbox = ttk.Frame(f)
        rbox.grid(row=row, column=1, sticky='w', pady=4)
        rsw = tk.Label(rbox, width=3, relief='solid', bd=1, bg=self._safe_color(self.vars['reticle_color'].get(), '#a0a6ad'))
        rsw.pack(side='left')
        self.swatches['reticle_color'] = rsw
        ttk.Entry(rbox, textvariable=self.vars['reticle_color'], width=10).pack(side='left', padx=(6, 6))
        ttk.Button(rbox, text='Выбрать…', command=lambda: self._pick_color('reticle_color')).pack(side='left')
        row += 1

        # Live card preview
        lf = ttk.LabelFrame(f, text='Предпросмотр карточки', padding=8)
        lf.grid(row=row, column=0, columnspan=2, sticky='ew', pady=(8, 0))
        self.preview_cv = tk.Canvas(lf, height=76, bg='#e6e8ec', highlightthickness=0, bd=0)
        self.preview_cv.pack(fill='x')

        for k in st.STYLE_KEYS:
            self.vars[k].trace_add('write', lambda *_: self._update_preview())

    def _build_advanced(self, f):
        ttk = self.ttk
        f.columnconfigure(1, weight=1)
        row = 0

        for key, lo, hi, inc in (
            ('dwell', 0.0, 5.0, 0.01),
            ('phrase_close_px', 2, 300, 5),
            ('region_w', 120, 2000, 20),
            ('region_h', 60, 1000, 10),
        ):
            ttk.Label(f, text=LABELS[key] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
            ttk.Spinbox(f, from_=lo, to=hi, increment=inc, width=10, textvariable=self.vars[key]).grid(
                row=row, column=1, sticky='w', pady=4)
            row += 1

        ttk.Checkbutton(f, text=LABELS['verbose'], variable=self.vars['verbose']).grid(
            row=row, column=0, columnspan=2, sticky='w', pady=4)
        row += 1

        ttk.Separator(f, orient='horizontal').grid(row=row, column=0, columnspan=2, sticky='ew', pady=8)
        row += 1

        ttk.Label(f, text='Параметры движка (применяются после перезапуска):', foreground='#555555').grid(
            row=row, column=0, columnspan=2, sticky='w', pady=(0, 4))
        row += 1

        ttk.Label(f, text=LABELS['device'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Combobox(f, textvariable=self.vars['device'], values=['auto', 'cuda', 'cpu'],
                     state='readonly', width=10).grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['model_dir'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        mbox = ttk.Frame(f)
        mbox.grid(row=row, column=1, sticky='ew', pady=4)
        ttk.Entry(mbox, textvariable=self.vars['model_dir'], width=24).pack(side='left', fill='x', expand=True)
        ttk.Button(mbox, text='Обзор…', command=self._browse_model_dir).pack(side='left', padx=(6, 0))
        row += 1

        ttk.Label(f, text=LABELS['beam'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=1, to=8, width=8, textvariable=self.vars['beam']).grid(row=row, column=1, sticky='w', pady=4)
        row += 1

        ttk.Label(f, text=LABELS['threads'] + ':').grid(row=row, column=0, sticky='w', pady=4, padx=(0, 12))
        ttk.Spinbox(f, from_=1, to=32, width=8, textvariable=self.vars['threads']).grid(row=row, column=1, sticky='w', pady=4)

    # -- interactive helpers
    @staticmethod
    def _safe_color(raw: str, fallback: str = '#3b3e43') -> str:
        s = raw.strip()
        return s if st._COLOR.match(s) else fallback

    def _pick_color(self, key: str):
        cur = self._safe_color(self.vars[key].get(), st.DEFAULTS[key])
        _rgb, hx = self.colorchooser.askcolor(color=cur, parent=self.top, title=LABELS[key])
        if hx:
            self.vars[key].set(hx.lower())

    def _browse_model_dir(self):
        base = lc.app_dir()
        cur = self.vars['model_dir'].get().strip()
        init = cur if os.path.isabs(cur) else os.path.join(base, cur)
        if not os.path.isdir(init):
            init = base
        chosen = self.filedialog.askdirectory(parent=self.top, initialdir=init, title='Выбор папки модели')
        if not chosen:
            return
        try:
            rel = os.path.relpath(chosen, base)
            if not rel.startswith('..'):
                chosen = rel.replace('\\', '/')
        except ValueError:
            pass
        self.vars['model_dir'].set(chosen)

    def _update_preview(self):
        if not hasattr(self, 'preview_cv'):
            return
        bg = self._safe_color(self.vars['background'].get(), st.DEFAULTS['background'])
        fg = self._safe_color(self.vars['text_color'].get(), st.DEFAULTS['text_color'])
        rc = self._safe_color(self.vars['reticle_color'].get(), st.DEFAULTS['reticle_color'])
        if 'background' in self.swatches:
            self.swatches['background'].configure(bg=bg)
        if 'text_color' in self.swatches:
            self.swatches['text_color'].configure(bg=fg)
        if 'reticle_color' in self.swatches:
            self.swatches['reticle_color'].configure(bg=rc)

        fam = self.vars['font'].get().strip() or 'Tahoma'
        try:
            pt = max(6, min(32, int(self.vars['font_size'].get())))
        except Exception:
            pt = 12
        try:
            px = max(0, min(30, int(self.vars['padding_x'].get())))
        except Exception:
            px = 6
        try:
            py = max(0, min(20, int(self.vars['padding_y'].get())))
        except Exception:
            py = 3
        bold1 = bool(self.vars['bold_word'].get())
        bold2 = bool(self.vars['bold_in_context'].get())

        f_reg = self.tkfont.Font(root=self.top, family=fam, size=-round(pt * 96 / 72))
        f_bold = self.tkfont.Font(root=self.top, family=fam, size=-round(pt * 96 / 72), weight='bold')
        ls = f_reg.metrics('linespace')

        cv = self.preview_cv
        cv.delete('all')
        w1 = (f_bold if bold1 else f_reg).measure('возмущение')
        p_pre = 'Это вызвало широкое '
        p_hit = 'возмущение'
        p_end = '.'
        w2_pre = f_reg.measure(p_pre)
        w2_hit = (f_bold if bold2 else f_reg).measure(p_hit)
        w2_end = f_reg.measure(p_end)
        cw = max(w1, w2_pre + w2_hit + w2_end) + px * 2
        ch = ls * 2 + py * 2
        ox, oy = 12, 8

        cv.configure(height=max(64, ch + 16))
        # Draw rounded card rectangle on canvas
        r = 6
        x0, y0, x1, y1 = ox, oy, ox + cw, oy + ch
        cv.create_rectangle(x0 + r, y0, x1 - r, y1, fill=bg, outline=bg)
        cv.create_rectangle(x0, y0 + r, x1, y1 - r, fill=bg, outline=bg)
        for cx, cy in ((x0, y0), (x1 - 2 * r, y0), (x0, y1 - 2 * r), (x1 - 2 * r, y1 - 2 * r)):
            cv.create_oval(cx, cy, cx + 2 * r, cy + 2 * r, fill=bg, outline=bg)

        cv.create_text(x0 + px, y0 + py, text='возмущение', font=f_bold if bold1 else f_reg, fill=fg, anchor='nw')
        y2 = y0 + py + ls - 1
        cv.create_text(x0 + px, y2, text=p_pre, font=f_reg, fill=fg, anchor='nw')
        cv.create_text(x0 + px + w2_pre, y2, text=p_hit, font=f_bold if bold2 else f_reg, fill=fg, anchor='nw')
        cv.create_text(x0 + px + w2_pre + w2_hit, y2, text=p_end, font=f_reg, fill=fg, anchor='nw')

        # Show reticle corner sample around the preview area when enabled
        if bool(self.vars['reticle'].get()):
            try:
                rw = max(2, min(40, int(self.vars['reticle_width'].get())))
            except Exception:
                rw = 5
            try:
                rh = max(2, min(28, int(self.vars['reticle_height'].get())))
            except Exception:
                rh = 5
            try:
                rt = max(1, min(8, int(self.vars['reticle_thickness'].get())))
            except Exception:
                rt = 1
            rx0, ry0, rx1, ry1 = 4, 3, max(x1 + 8, 260), max(y1 + 5, 58)
            for bx0, by0, bx1, by1 in (
                (rx0, ry0, rx0 + rw, ry0 + rt), (rx0, ry0, rx0 + rt, ry0 + rh),
                (rx1 - rw, ry0, rx1, ry0 + rt), (rx1 - rt, ry0, rx1, ry0 + rh),
                (rx0, ry1 - rt, rx0 + rw, ry1), (rx0, ry1 - rh, rx0 + rt, ry1),
                (rx1 - rw, ry1 - rt, rx1, ry1), (rx1 - rt, ry1 - rh, rx1, ry1),
            ):
                cv.create_rectangle(bx0, by0, bx1, by1, fill=rc, width=0)

    # -- hotkey capture inside dialog
    def _start_capture(self, key_name: str):
        self._stop_capture()
        self.capturing_key = key_name
        self.hotkey_btns[key_name].configure(text='Нажми клавиши…')
        self.status_var.set('Нажми сочетание (модификатор + клавиша или F1–F24). Esc — отмена.')
        self.status_lbl.configure(fg='#1b5e20')
        self.app.hotkeys.capturing = True

    def _stop_capture(self):
        if self.capturing_key and self.capturing_key in self.hotkey_btns:
            self.hotkey_btns[self.capturing_key].configure(text='Назначить…')
        self.capturing_key = None
        self.app.hotkeys.capturing = False

    def on_captured(self, combo):
        if not self.capturing_key:
            return
        key_name = self.capturing_key
        if combo is None:
            self._stop_capture()
            self.status_var.set('')
            return
        mods, key = combo
        if not self.valid_hotkey(mods, key):
            self.status_lbl.configure(fg='#b00020')
            self.status_var.set('Нужен модификатор (Ctrl, Alt, Shift, Win) или клавиша F1–F24')
            return
        hk = self.format_hotkey(mods, key)
        self.vars[key_name].set(hk)
        self.hotkey_labels[key_name].set(self.display_hotkey(hk))
        self._stop_capture()
        self.status_var.set('')

    def _reset_defaults(self):
        self._stop_capture()
        self._load_vars(st.DEFAULTS)
        self._update_preview()
        self.status_lbl.configure(fg='#555555')
        self.status_var.set('Значения сброшены на стандартные. Нажми «Сохранить» или «Применить».')

    def _open_ini(self):
        st.ensure_file(self.app.cfg)
        if sys.platform == 'win32':
            try:
                os.startfile(st.SETTINGS_PATH)
            except OSError as e:
                self.status_lbl.configure(fg='#b00020')
                self.status_var.set(f'Не удалось открыть settings.ini: {e}')

    def _save(self, close_after: bool):
        self._stop_capture()
        raw = {k: v.get() for k, v in self.vars.items()}
        new_cfg, err = validate_form(raw)
        if err or new_cfg is None:
            self.status_lbl.configure(fg='#b00020')
            self.status_var.set(err)
            return
        restart_changed = self.app.apply_new_settings(new_cfg)
        if restart_changed:
            msg = 'Настройки сохранены. Для применения параметров движка перезапусти Transcursor.'
            if close_after:
                self.close()
                self.messagebox.showinfo('Transcursor', msg, parent=self.app.card.root)
            else:
                self.status_lbl.configure(fg='#8a5300')
                self.status_var.set(msg)
        else:
            if close_after:
                self.close()
            else:
                self.status_lbl.configure(fg='#1b5e20')
                self.status_var.set('Настройки сохранены и применены.')

    def close(self):
        self._stop_capture()
        if self.top is not None:
            self.top.destroy()
            self.top = None
        self.on_close()
