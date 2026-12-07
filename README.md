# Transcursor

[English](#english) | [Русский](#русский)

---

## English

**Transcursor** is a 100% local Windows system-tray translator (`en -> ru`) that translates words under your mouse cursor, copied clipboard phrases, and selected screen regions without switching windows or sending anything over the network.

### Features
- **Word under cursor**: Hover over any English word while active (tray dot: yellow = loading models, gray = off, green = on, red = load error) to get a compact borderless overlay card showing:
  - Line 1: word translation (1–5 variants separated by ` | `)
  - Line 2: full OCR line translation for context, with the hovered word's translation highlighted in **bold** (fast stem matching with ~15 ms `score_batch` occlusion alignment fallback when context chooses a different Russian word)
- **Fast two-stage OCR**: RapidOCR (`Det` first, then `Rec` only on the 1–2 lines near the cursor, ~55 ms on CPU), with crop-edge partial word trimming to avoid translation hallucinations.
- **Clipboard phrase translation (`Ctrl+C`)**: Translates copied English sentences and multi-sentence paragraphs (automatically split and batch-translated so nothing is truncated). Built-in privacy and noise filters reject password manager clipboard markers, URLs, file paths, hashes/keys, code snippets, numbers, and non-English text.
- **Screen region capture**: Press the region hotkey (default `Ctrl+Alt+R`, configurable in tray menu or `settings.ini`) or click *«Перевести область»* in the tray menu to drag a rectangle over images, videos, games, or PDFs — works even when continuous mode is off.
- **Non-intrusive overlay**: Topmost, click-through, never steals focus, and hidden from screen capture via `WDA_EXCLUDEFROMCAPTURE` (Windows 10 2004+).
- **Offline & private**: Runs locally on CTranslate2 + `tokenizers` (NLLB-200 distilled 1.3B int8 on CUDA/CPU with safe auto-fallback to CPU, or lightweight `quickmt-en-ru`) and RapidOCR. No telemetry, no cloud APIs, screen crops stay in memory only.

### Quick Start (Windows 10/11)

```bat
cd proto
pip install -r requirements.txt
python -c "from huggingface_hub import snapshot_download as s; s('OpenNMT/nllb-200-distilled-1.3B-ct2-int8', local_dir='models/nllb-1.3b')"
python -c "from rapidocr import RapidOCR; RapidOCR()"
start_tray.bat
```

For NVIDIA GPU acceleration (`device = auto` or `cuda` in `settings.ini`):
```bat
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

### Configuration (GUI & `proto/settings.ini`)
Click **«Настройки…»** in the tray menu to edit every setting in a tabbed window (with live card preview, color pickers, font selector, hotkey capture, and model folder browser). All settings are stored in `settings.ini` next to the app (or `Transcursor.exe`) and hot-reloaded within 1 second (except `beam`, `threads`, `device`, `model_dir` which require a restart).

- `[general]`: `hotkey` (default `ctrl+alt+t`), `region_hotkey` (default `ctrl+alt+r`), `variants` (`1`–`5`), `context`, `clipboard`, `clip_min_words`, `clip_max_chars` (`1200`).
- `[appearance]`: `font`, `font_size`, `background`, `text_color`, `padding_x`, `padding_y`, `bold_word`, `bold_in_context`. List installed fonts: `python proto/src/lookup.py --list-fonts`.
- `[advanced]`: `dwell`, `region_w`, `region_h`, `beam`, `threads`, `device` (`auto`/`cuda`/`cpu`), `model_dir`, `phrase_close_px`, `verbose`.

### Project Structure

```text
proto/
├── start_tray.bat            # Launch without console window
├── lookup_tray.pyw           # Entry point (pythonw / PyInstaller)
├── requirements.txt          # Python dependencies
├── src/
│   ├── tray_app.py           # Tray icon, hotkeys, worker loop, clipboard & region flow
│   ├── settings_ui.py        # Tabbed Settings UI (all settings.ini options + live card preview)
│   ├── lookup_core.py        # RapidOCR two-stage engine, NLLB/quickmt translators, alignment
│   ├── lookup.py             # Overlay Card, RegionSelector, screen capture, CLI tools
│   └── app_settings.py       # settings.ini schema, validation, live reload & migration
├── packaging/
│   ├── Transcursor.spec          # PyInstaller onedir spec (excludes torch/transformers)
│   ├── version_info.py           # Windows PE Version Info (tray name "Transcursor")
│   ├── build_exe.bat             # Build script -> proto/dist/Transcursor/Transcursor.exe
│   ├── install_prerequisites.bat # Standalone dist installer (VC++ Redist, NLLB model, optional CUDA)
│   └── transcursor.ico           # Windows app icon
└── tests/
    ├── test_settings.py      # Config & migration tests
    ├── test_core.py          # OCR helpers, filters, sentence split & alignment unit tests
    ├── test_app.py           # Hotkeys, worker loop & race-condition tests
    ├── test_integration.py   # End-to-end tests with RapidOCR & NLLB-1.3B
    └── words_unresolved.txt  # Hard word benchmark list
```

### Testing & Building `.exe`

```bat
python -m unittest discover -s proto/tests -v
python proto/src/lookup.py --selftest
python proto/src/lookup.py --words proto/tests/words_unresolved.txt

pip install pyinstaller
proto\packaging\build_exe.bat
```

Standalone output: `proto\dist\Transcursor\Transcursor.exe` alongside `install_prerequisites.bat`. On any fresh Windows PC (no Python required), run `install_prerequisites.bat` to install Visual C++ Redistributable x64, download `models\nllb-1.3b`, optionally fetch NVIDIA CUDA cuBLAS 12 DLLs into `cuda\`, and verify the setup with `Transcursor.exe --check`.

### Model & Component Licenses
- **NLLB-200** (`OpenNMT/nllb-200-distilled-1.3B-ct2-int8`): CC-BY-NC-4.0 (non-commercial use)
- **quickmt-en-ru** (optional fallback): CC BY 4.0
- **RapidOCR**: Apache-2.0

---

## Русский

**Transcursor** — полностью локальный Windows-переводчик (`en -> ru`) в системном трее: переводит слова под курсором, скопированные фразы и выделенные рамкой области экрана без переключения окон и без отправки данных в сеть.

### Возможности
- **Слово под курсором**: когда режим включён (значок в трее: жёлтая точка = загрузка моделей, серая = выключен, зелёная = включён, красная = ошибка загрузки), достаточно навести курсор на английское слово — рядом появится компактная карточка без рамок:
  - Строка 1: перевод слова (1–5 вариантов через ` | `)
  - Строка 2: перевод всей строки OCR для контекста, где перевод слова под курсором выделен **полужирным** (быстрый поиск по основе + fallback на occlusion-выравнивание через `score_batch` за ~15 мс, если в контексте модель выбрала другое русское слово)
- **Быстрый двухступенчатый OCR**: RapidOCR сначала ищет строки (`Det`), а распознаёт (`Rec`) только 1–2 строки рядом с курсором (~55 мс на CPU); обрезанные слова по краям кропа отбрасываются, чтобы модель не галлюцинировала.
- **Перевод фраз из буфера (`Ctrl+C`)**: переводит скопированный английский текст целиком, включая многопредложные абзацы (разбиение на предложения + батчевый перевод). Фильтры отсекают приватные данные менеджеров паролей, ссылки, пути, e-mail, ключи/хеши, код, числа и не-английский текст.
- **Рамка по экрану**: горячая клавиша области (по умолчанию `Ctrl+Alt+R`, настраивается в меню трея или в `settings.ini`) либо пункт *«Перевести область»* открывают выделение прямоугольника для OCR и перевода текста на картинках, видео, играх и PDF — работает даже при выключенном непрерывном режиме.
- **Ненавязчивая карточка**: поверх всех окон, не перехватывает фокус и клики, скрыта от захвата экрана через `WDA_EXCLUDEFROMCAPTURE` (Windows 10 2004+).
- **Приватность и оффлайн**: всё работает локально на CTranslate2 + `tokenizers` (NLLB-200 distilled 1.3B int8 на CUDA/CPU с безопасным откатом на CPU либо лёгкая `quickmt-en-ru`) и RapidOCR. В сеть ничего не уходит, скриншоты живут только в памяти.

### Быстрый старт (Windows 10/11)

```bat
cd proto
pip install -r requirements.txt
python -c "from huggingface_hub import snapshot_download as s; s('OpenNMT/nllb-200-distilled-1.3B-ct2-int8', local_dir='models/nllb-1.3b')"
python -c "from rapidocr import RapidOCR; RapidOCR()"
start_tray.bat
```

Для ускорения на GPU NVIDIA (`device = auto` или `cuda` в `settings.ini`):
```bat
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

### Настройки (окно «Настройки…» и `proto/settings.ini`)
Все параметры доступны через пункт **«Настройки…»** в меню трея (вкладки «Основные», «Внешний вид» с живым предпросмотром карточки, выбором цвета и шрифта, «Дополнительно» с выбором папки модели). Файл `settings.ini` создаётся автоматически рядом с приложением (или `Transcursor.exe`), ручные правки подхватываются за секунду, кроме `beam`, `threads`, `device`, `model_dir` (нужен перезапуск).

- `[general]`: `hotkey` (по умолчанию `ctrl+alt+t`), `region_hotkey` (по умолчанию `ctrl+alt+r`), `variants` (`1`–`5`), `context`, `clipboard`, `clip_min_words`, `clip_max_chars` (`1200`).
- `[appearance]`: `font`, `font_size`, `background`, `text_color`, `padding_x`, `padding_y`, `bold_word`, `bold_in_context`. Список установленных шрифтов: `python proto/src/lookup.py --list-fonts`.
- `[advanced]`: `dwell`, `region_w`, `region_h`, `beam`, `threads`, `device` (`auto`/`cuda`/`cpu`), `model_dir`, `phrase_close_px`, `verbose`.

### Тесты и сборка `.exe`

```bat
python -m unittest discover -s proto/tests -v
python proto/src/lookup.py --selftest
python proto/src/lookup.py --words proto/tests/words_unresolved.txt

pip install pyinstaller
proto\packaging\build_exe.bat
```

Готовая сборка: `proto\dist\Transcursor\Transcursor.exe` вместе с `install_prerequisites.bat`. На чистом ПК с Windows (без Python) достаточно запустить `install_prerequisites.bat` — скрипт проверит и установит Visual C++ Redistributable x64, скачает модель `models\nllb-1.3b`, при наличии видеокарты NVIDIA предложит скачать DLL cuBLAS 12 в папку `cuda\` и выполнит проверку `Transcursor.exe --check`.

### Лицензии моделей и библиотек
- **NLLB-200** (`OpenNMT/nllb-200-distilled-1.3B-ct2-int8`): CC-BY-NC-4.0 (некоммерческое использование)
- **quickmt-en-ru** (запасная модель): CC BY 4.0
- **RapidOCR**: Apache-2.0

---

Подробная спецификация и журнал архитектурных решений: [claude/STATE.md](claude/STATE.md).
