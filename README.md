# Transcursor

Локальный Windows-переводчик (`en -> ru`) в трее: переводит слова под курсором, скопированные фразы и выделенные рамкой области экрана без отправки данных в сеть.

## Основные возможности
- **Слово под курсором**: быстрый двухступенчатый OCR (~55 мс на CPU через RapidOCR) + перевод слова и строки контекста с точным полужирным выделением переведённого слова в контексте (стем-поиск + occlusion-выравнивание через `score_batch`).
- **Скопированные фразы (`Ctrl+C`)**: автоматический многопредложный перевод с фильтрами от паролей, ссылок, кода и не-английского текста.
- **Рамка по экрану**: выделение любой области экрана (картинки, видео, игры, PDF) горячей клавишей или из меню трея.
- **Оверлей-карточка**: не перехватывает фокус и клики, исключена из захвата экрана (`WDA_EXCLUDEFROMCAPTURE`), полностью настраивается на лету через `settings.ini`.
- **Локальные модели**: NLLB-200 distilled 1.3B int8 (CTranslate2 + `tokenizers`, CUDA/CPU с авто-откатом) или `quickmt-en-ru`.
- **Автономная сборка**: готовый `Transcursor.spec` и `build_exe.bat` под PyInstaller.

## Быстрый старт
```bat
cd proto
pip install -r requirements.txt
python -c "from huggingface_hub import snapshot_download as s; s('OpenNMT/nllb-200-distilled-1.3B-ct2-int8', local_dir='models/nllb-1.3b')"
python -c "from rapidocr import RapidOCR; RapidOCR()"
start_tray.bat
```
Для работы NLLB на GPU NVIDIA (`device = cuda` или `auto`):
```bat
pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```

## Тестирование и сборка `.exe`
```bat
python -m unittest discover -s proto/tests -v
proto\build_exe.bat
```

Подробности по настройкам и архитектуре см. в [proto/README.md](proto/README.md) и [claude/STATE.md](claude/STATE.md).
