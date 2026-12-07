"""Settings of the tray translator: a plain text file settings.ini next to the app.

The file is written with comments on first start. It can be edited by hand; the running app notices the change
within a second. A wrong value is ignored (the default is used) and the reason goes to lookup_tray.log.
Saving from the app (the hotkey dialog) rewrites the whole file with the same comments.
"""
from __future__ import annotations

import configparser
import json
import os
import re
import sys
from collections import namedtuple


def _base_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


HERE = _base_dir()
SETTINGS_PATH = os.path.join(HERE, 'settings.ini')
LEGACY_JSON = os.path.join(HERE, 'settings.json')

S = namedtuple('S', 'section key default kind lo hi comment')

SPEC = [
    S('general', 'hotkey', 'ctrl+alt+t', 'hotkey', None, None,
      'Сочетание клавиш, которое включает и выключает непрерывный режим.\n'
      'Модификаторы ctrl, alt, shift, win и одна клавиша, например: ctrl+alt+t, ctrl+shift+f9 или просто f9.\n'
      'Проще менять через меню значка в трее.'),
    S('general', 'region_hotkey', 'ctrl+alt+r', 'hotkey', None, None,
      'Сочетание клавиш для перевода выделенной рамкой области экрана (картинки, видео, PDF).\n'
      'Работает даже при выключенном непрерывном режиме.'),
    S('general', 'reticle_hotkey', 'ctrl+alt+g', 'hotkey', None, None,
      'Сочетание клавиш для быстрого включения и выключения прицела области захвата (уголки 5×5 px).'),
    S('general', 'variants', 1, 'int', 1, 5,
      'Сколько вариантов перевода слова показывать в первой строке (1-5). Варианты разделены " | ".'),
    S('general', 'context', True, 'bool', None, None,
      'Вторая строка: перевод всей строки с контекстом (yes или no).'),
    S('general', 'clipboard', True, 'bool', None, None,
      'Переводить фразу, когда ты копируешь английский текст (Ctrl+C). Работает, пока режим включён (зелёная точка). yes или no.'),
    S('general', 'clip_min_words', 2, 'int', 1, 50,
      'Фильтр буфера: минимум слов в тексте. Одиночные слова, ссылки и пароли без пробелов не переводятся.'),
    S('general', 'clip_max_chars', 1200, 'int', 20, 5000,
      'Фильтр буфера: длиннее этого текст не переводится. Не переводятся также русский текст, ссылки, пути, код и данные из менеджеров паролей.'),
    S('appearance', 'font', 'Tahoma', 'str', None, None,
      'Шрифт карточки. Список установленных шрифтов: python src/lookup.py --list-fonts'),
    S('appearance', 'font_size', 12, 'int', 6, 48,
      'Размер шрифта в пунктах.'),
    S('appearance', 'background', '#3b3e43', 'color', None, None,
      'Цвет фона карточки, #RRGGBB (по умолчанию тёмно-серый).'),
    S('appearance', 'text_color', '#ffffff', 'color', None, None,
      'Цвет текста, #RRGGBB.'),
    S('appearance', 'padding_x', 6, 'int', 0, 40,
      'Отступ текста от края карточки по горизонтали, в пикселях.'),
    S('appearance', 'padding_y', 3, 'int', 0, 40,
      'Отступ текста от края карточки по вертикали, в пикселях.'),
    S('appearance', 'card_max_width', 460, 'int', 180, 1400,
      'Максимальная ширина карточки слова (в логических пикселях).'),
    S('appearance', 'phrase_max_width', 600, 'int', 220, 1600,
      'Максимальная ширина карточки фразы и выделенной области (в логических пикселях).'),
    S('appearance', 'bold_word', True, 'bool', None, None,
      'Перевод слова в первой строке карточки полужирным (yes или no).'),
    S('appearance', 'bold_in_context', True, 'bool', None, None,
      'Во второй строке выделять полужирным перевод этого слова, остальной текст обычный (yes или no).'),
    S('appearance', 'reticle', True, 'bool', None, None,
      'Показывать едва заметный прицел (4 уголка) по границам области захвата вокруг курсора (yes или no).'),
    S('appearance', 'reticle_width', 5, 'int', 2, 60,
      'Длина горизонтальной линии уголка прицела, в пикселях.'),
    S('appearance', 'reticle_height', 5, 'int', 2, 60,
      'Высота вертикальной линии уголка прицела, в пикселях.'),
    S('appearance', 'reticle_thickness', 1, 'int', 1, 10,
      'Толщина линий прицела, в пикселях.'),
    S('appearance', 'reticle_opacity', 35, 'int', 5, 100,
      'Прозрачность уголков прицела в процентах (5-100, меньше — менее заметно).'),
    S('appearance', 'reticle_color', '#a0a6ad', 'color', None, None,
      'Цвет уголков прицела, #RRGGBB.'),
    S('advanced', 'dwell', 0.12, 'float', 0.0, 5.0,
      'Сколько секунд курсор должен постоять на месте перед новым переводом.'),
    S('advanced', 'region_w', 560, 'int', 120, 2000,
      'Ширина области захвата вокруг курсора, в физических пикселях.'),
    S('advanced', 'region_h', 150, 'int', 60, 1000,
      'Высота области захвата вокруг курсора.'),
    S('advanced', 'beam', 2, 'int', 1, 8,
      'Ширина луча перевода: больше точнее, но медленнее. Применяется после перезапуска.'),
    S('advanced', 'threads', 4, 'int', 1, 32,
      'Потоки процессора для OCR и перевода. Применяется после перезапуска.'),
    S('advanced', 'device', 'auto', 'choice:cpu,cuda,auto', None, None,
      'Где считать перевод: cpu, cuda или auto. Применяется после перезапуска.'),
    S('advanced', 'model_dir', 'models/nllb-1.3b', 'str', None, None,
      'Папка модели перевода (относительно папки приложения). Применяется после перезапуска.'),
    S('advanced', 'phrase_close_px', 12, 'int', 2, 300,
      'Карточка перевода фразы или области закрывается, когда мышь сдвинулась больше чем на столько пикселей.'),
    S('advanced', 'verbose', False, 'bool', None, None,
      'Писать в лог найденное слово и перевод (yes или no). По умолчанию в лог попадают только тайминги и ошибки.'),
]

SECTION_TITLES = {'general': 'general', 'appearance': 'appearance', 'advanced': 'advanced'}
DEFAULTS = {s.key: s.default for s in SPEC}
RESTART_KEYS = {'beam', 'threads', 'device', 'model_dir'}
STYLE_KEYS = {
    'font', 'font_size', 'background', 'text_color', 'padding_x', 'padding_y',
    'card_max_width', 'phrase_max_width',
    'bold_word', 'bold_in_context',
    'reticle', 'reticle_width', 'reticle_height', 'reticle_thickness',
    'reticle_opacity', 'reticle_color',
    'region_w', 'region_h',
}

HEADER = (
    '# Настройки переводчика в трее. Обычный текстовый файл, его можно править вручную.\n'
    '# Изменения подхватываются в течение секунды, кроме помеченных "после перезапуска".\n'
    '# Строки с # в начале игнорируются. Неверное значение заменяется значением по умолчанию.\n'
)

_MODS = {'ctrl', 'alt', 'shift', 'win'}
_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
_TRUE = {'yes', 'true', '1', 'on', 'да'}
_FALSE = {'no', 'false', '0', 'off', 'нет'}


def check_hotkey(s: str) -> str:
    parts = [p for p in s.lower().replace(' ', '').split('+') if p]
    mods = [p for p in parts if p in _MODS]
    keys = [p for p in parts if p not in _MODS]
    if len(keys) != 1 or not re.fullmatch(r'[a-z0-9_]+', keys[0]):
        raise ValueError('нужна ровно одна клавиша, например ctrl+alt+t')
    if not mods and not re.fullmatch(r'f\d{1,2}', keys[0]):
        raise ValueError('нужен модификатор (ctrl, alt, shift, win) или клавиша F1-F24')
    order = [m for m in ('ctrl', 'alt', 'shift', 'win') if m in mods]
    return '+'.join(order + keys)


def coerce(spec: S, raw: str):
    raw = raw.strip()
    k = spec.kind
    if k == 'hotkey':
        return check_hotkey(raw)
    if k == 'bool':
        low = raw.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise ValueError('ожидается yes или no')
    if k in ('int', 'float'):
        v = int(raw) if k == 'int' else float(raw.replace(',', '.'))
        if (spec.lo is not None and v < spec.lo) or (spec.hi is not None and v > spec.hi):
            raise ValueError(f'допустимо от {spec.lo} до {spec.hi}')
        return v
    if k == 'color':
        if not _COLOR.match(raw):
            raise ValueError('ожидается цвет вида #RRGGBB')
        return raw.lower()
    if k.startswith('choice:'):
        opts = k.split(':', 1)[1].split(',')
        if raw.lower() not in opts:
            raise ValueError('допустимо: ' + ', '.join(opts))
        return raw.lower()
    if not raw:
        raise ValueError('пустое значение')
    return raw


def _fmt(v) -> str:
    return ('yes' if v else 'no') if isinstance(v, bool) else str(v)


def render(cfg: dict) -> str:
    out = [HEADER]
    section = None
    for s in SPEC:
        if s.section != section:
            section = s.section
            out.append(f'\n[{section}]')
        for line in s.comment.split('\n'):
            out.append(f'# {line}')
        out.append(f'{s.key} = {_fmt(cfg.get(s.key, s.default))}')
    return '\n'.join(out) + '\n'


def load(path: str | None = None):
    """-> (cfg, warnings). A missing file gives the defaults; settings.json from older versions is imported once."""
    path = path or SETTINGS_PATH
    cfg = dict(DEFAULTS)
    warns: list[str] = []
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None)
    if os.path.exists(path):
        try:
            cp.read(path, encoding='utf-8-sig')
        except configparser.Error as e:
            return cfg, [f'файл настроек не разобран: {e}']
    elif os.path.exists(LEGACY_JSON) and path == SETTINGS_PATH:
        try:
            with open(LEGACY_JSON, encoding='utf-8') as f:
                old = json.load(f)
            for s in SPEC:
                if s.key in old:
                    try:
                        cfg[s.key] = coerce(s, _fmt(old[s.key]))
                    except ValueError:
                        pass
        except Exception:
            pass
        return cfg, warns
    for s in SPEC:
        if cp.has_option(s.section, s.key):
            try:
                cfg[s.key] = coerce(s, cp.get(s.section, s.key))
            except ValueError as e:
                warns.append(f'{s.key}: {e}; использовано {_fmt(s.default)}')
    return cfg, warns


def save(cfg: dict, path: str | None = None) -> None:
    path = path or SETTINGS_PATH
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(render(cfg))
    os.replace(tmp, path)


def ensure_file(cfg: dict, path: str | None = None) -> None:
    """Create the file on first start. If an older file lacks new settings, rewrite it with them
    (current values kept, hand-written comments lost; the old file is copied to settings.ini.bak)."""
    path = path or SETTINGS_PATH
    if not os.path.exists(path):
        save(cfg, path)
        return
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=None)
    try:
        cp.read(path, encoding='utf-8-sig')
    except configparser.Error:
        return
    if any(not cp.has_option(s.section, s.key) for s in SPEC):
        import shutil
        shutil.copyfile(path, path + '.bak')
        save(cfg, path)


def mtime(path: str | None = None) -> float:
    try:
        return os.path.getmtime(path or SETTINGS_PATH)
    except OSError:
        return 0.0
