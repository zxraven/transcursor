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
- **Subtle capture reticle**: Optional faint `5×5 px` corner brackets (`reticle`, `reticle_opacity`, `reticle_color`) following the cursor to show the exact `region_w × region_h` OCR capture area — fully click-through and invisible to OCR (`WDA_EXCLUDEFROMCAPTURE`).
- **Non-intrusive overlay**: Topmost, click-through, never steals focus, and hidden from screen capture via `WDA_EXCLUDEFROMCAPTURE` (Windows 10 2004+).
- **Offline & private**: Runs locally on CTranslate2 + `tokenizers` (NLLB-200 distilled 1.3B int8 on CUDA/CPU with safe auto-fallback to CPU, or lightweight `quickmt-en-ru`) and RapidOCR. No telemetry, no cloud APIs, screen crops stay in memory only.

### Performance & Resource Usage
Measured on Windows 11 with **NVIDIA RTX 4090 (CUDA)**, **NLLB-200 distilled 1.3B (int8, `beam = 3`)**, and **RapidOCR (CPU, `threads = 4`)** across 100+ live lookups:

| Metric | Value |
| --- | --- |
| Additional VRAM usage (CUDA, NLLB-1.3B int8) | **~2.3 GB** |
| Startup / model load + warm-up | **~2.3 s** |
| Screen grab (`560×150`) | **~5 ms** (median) |
| Two-stage OCR (`Det` + single-line `Rec`, CPU) | **~62 ms** (median, 42–94 ms) |
| Word + context translation + alignment (CUDA) | **~176 ms** (median; `0 ms` on cache hit) |
| Total hover-to-card latency (after `dwell`) | **~240 ms** |
| Multi-sentence clipboard phrase (300–710 chars) | **~390–540 ms** |
| Full screen region capture (~710 chars, OCR + NMT) | **~1.4 s** (~680 ms OCR + ~730 ms translate) |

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

- `[general]`: `hotkey` (default `ctrl+alt+t`), `region_hotkey` (default `ctrl+alt+r`), `reticle_hotkey` (default `ctrl+alt+g`), `variants` (`1`–`5`), `context`, `clipboard`, `clip_min_words`, `clip_max_chars` (`1200`).
- `[appearance]`: `font`, `font_size`, `background`, `text_color`, `padding_x`, `padding_y`, `card_max_width`, `phrase_max_width`, `bold_word`, `bold_in_context`, `reticle`, `reticle_width`, `reticle_height`, `reticle_thickness`, `reticle_opacity`, `reticle_color`. List installed fonts: `python proto/src/lookup.py --list-fonts`.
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
- **Transcursor source code**: [MIT License](LICENSE)
- **NLLB-200** (`OpenNMT/nllb-200-distilled-1.3B-ct2-int8`): CC-BY-NC-4.0 (non-commercial use)
- **quickmt-en-ru** (optional fallback): CC BY 4.0
- **RapidOCR**: Apache-2.0

### Disclaimer
- **Provided "As Is"**: This software is provided **"AS IS"**, without warranty of any kind, express or implied, including but not limited to merchantability, fitness for a particular purpose, accuracy, reliability, or uninterrupted operation.
- **No Liability**: The author shall not be held liable for any direct, indirect, incidental, special, or consequential damages, data loss, system instability, or any decisions made based on the output of this software.
- **OCR & Machine Translation Accuracy**: Optical character recognition and neural machine translation are inherently imperfect and may produce errors, omissions, or hallucinations. Do not rely on Transcursor for medical, legal, financial, or safety-critical purposes.
- **System Hooks, Clipboard & Anti-Cheat / Antivirus**: Transcursor uses Windows global keyboard/mouse hooks, reads clipboard text when enabled, and captures local screen regions in memory. Antivirus/EDR solutions or game anti-cheat systems may flag or restrict global hooks or screen capture; use at your own risk (especially alongside online games with kernel-level anti-cheat).
- **Third-Party Downloads & Licenses**: Models and runtime redistributables downloaded via `install_prerequisites.bat` or `pip` (HuggingFace, PyPI, Microsoft, NVIDIA) are third-party components governed by their respective licenses and terms. You are solely responsible for complying with those licenses (including the non-commercial CC-BY-NC-4.0 license of NLLB-200).
- **Use at Your Own Risk**: Installing and running this software is entirely at your own discretion and risk.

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
- **Прицел области захвата**: опциональные едва заметные уголки `5×5 px` по краям области OCR вокруг курсора (`reticle`, `reticle_opacity`, `reticle_color`) — полностью прозрачны для кликов и не попадают в захват экрана (`WDA_EXCLUDEFROMCAPTURE`).
- **Ненавязчивая карточка**: поверх всех окон, не перехватывает фокус и клики, скрыта от захвата экрана через `WDA_EXCLUDEFROMCAPTURE` (Windows 10 2004+).
- **Приватность и оффлайн**: всё работает локально на CTranslate2 + `tokenizers` (NLLB-200 distilled 1.3B int8 на CUDA/CPU с безопасным откатом на CPU либо лёгкая `quickmt-en-ru`) и RapidOCR. В сеть ничего не уходит, скриншоты живут только в памяти.

### Производительность и потребление ресурсов
Замеры на Windows 11 с **NVIDIA RTX 4090 (CUDA)**, моделью **NLLB-200 distilled 1.3B (int8, `beam = 3`)** и **RapidOCR (CPU, `threads = 4`)** по >100 живым срабатываниям из лога:

| Показатель | Значение |
| --- | --- |
| Потребление видеопамяти (CUDA, NLLB-1.3B int8) | **+2.3 ГБ VRAM** |
| Запуск и загрузка моделей с прогревом | **~2.3 с** |
| Захват области экрана (`560×150`) | **~5 мс** (медиана) |
| Двухступенчатый OCR (`Det` + `Rec` одной строки, CPU) | **~62 мс** (медиана, 42–94 мс) |
| Перевод слова + строки контекста + выравнивание (CUDA) | **~176 мс** (медиана; `0 мс` из кэша) |
| Полная задержка от срабатывания до карточки | **~240 мс** |
| Многопредложная фраза из буфера (300–710 символов) | **~390–540 мс** |
| Выделенная рамкой область (~710 символов, OCR + перевод) | **~1.4 с** (~680 мс OCR + ~730 мс перевод) |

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

- `[general]`: `hotkey` (по умолчанию `ctrl+alt+t`), `region_hotkey` (по умолчанию `ctrl+alt+r`), `reticle_hotkey` (по умолчанию `ctrl+alt+g`), `variants` (`1`–`5`), `context`, `clipboard`, `clip_min_words`, `clip_max_chars` (`1200`).
- `[appearance]`: `font`, `font_size`, `background`, `text_color`, `padding_x`, `padding_y`, `card_max_width`, `phrase_max_width`, `bold_word`, `bold_in_context`, `reticle`, `reticle_width`, `reticle_height`, `reticle_thickness`, `reticle_opacity`, `reticle_color`. Список установленных шрифтов: `python proto/src/lookup.py --list-fonts`.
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
- **Исходный код Transcursor**: [MIT License](LICENSE)
- **NLLB-200** (`OpenNMT/nllb-200-distilled-1.3B-ct2-int8`): CC-BY-NC-4.0 (только некоммерческое использование)
- **quickmt-en-ru** (запасная модель): CC BY 4.0
- **RapidOCR**: Apache-2.0

### Отказ от ответственности
- **Поставка «как есть» (AS IS)**: Программное обеспечение предоставляется **«КАК ЕСТЬ»**, без каких-либо явных или подразумеваемых гарантий, включая гарантии пригодности для конкретных целей, точности, надёжности и бесперебойной работы.
- **Отсутствие ответственности**: Автор не несёт ответственности за любой прямой, косвенный, случайный или сопутствующий ущерб, потерю данных, сбои в работе системы или любые решения, принятые на основе результатов работы приложения.
- **Точность OCR и машинного перевода**: Распознавание текста (OCR) и нейросетевой перевод могут содержать ошибки, искажения, пропуски или галлюцинации. Приложение не предназначено для использования в медицинских, юридических, финансовых или критически важных задачах.
- **Глобальные хуки, буфер обмена, антивирусы и античиты**: Приложение использует глобальные перехватчики клавиатуры/мыши Windows, читает текст из буфера обмена (когда режим включён) и захватывает участки экрана в оперативной памяти. Антивирусное ПО или античиты в онлайн-играх могут реагировать на глобальные хуки и захват экрана — пользователь запускает приложение на свой страх и риск (в том числе при запущенных играх со строгим античитом).
- **Сторонние модели и компоненты**: Модели и системные компоненты, загружаемые через `install_prerequisites.bat` или `pip` (HuggingFace, PyPI, Microsoft, NVIDIA), являются сторонними продуктами со своими лицензиями и условиями использования. Пользователь самостоятельно отвечает за соблюдение их лицензий (включая некоммерческую лицензию CC-BY-NC-4.0 для NLLB-200).
- **Использование на собственный риск**: Установка, настройка и использование приложения осуществляются исключительно по усмотрению и на риск пользователя.

---

Подробная спецификация и техническое состояние проекта (для разработчиков и любых AI-ассистентов): [PROJECT_STATE.md](PROJECT_STATE.md) и [AGENTS.md](AGENTS.md).
