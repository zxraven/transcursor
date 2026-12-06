"""Word-under-cursor lookup core: OCR a small screen crop, pick the word at the cursor, translate en->ru.

No UI and no OS hooks here, so it can be tested on any image.
OCR: RapidOCR (PP-OCR, ONNX, CPU). Translation: quickmt-en-ru (CTranslate2 + SentencePiece), CC BY 4.0.
"""
from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass

PUNCT = ' \t\r\n.,;:!?()[]{}<>"\'«»“”‘’…„/\\|*_#@$%^&+=~`-'


def add_cuda_dll_dirs():
    """Windows: make the cuBLAS/cuDNN DLLs from pip packages (nvidia-cublas-cu12, nvidia-cudnn-cu12) findable."""
    if os.name != 'nt':
        return
    import glob
    import site
    roots = list(site.getsitepackages()) + [site.getusersitepackages()]
    for root in roots:
        for d in glob.glob(os.path.join(root, 'nvidia', '*', 'bin')):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ['PATH'] = d + os.pathsep + os.environ.get('PATH', '')


@dataclass
class Hit:
    word: str            # cleaned word to translate
    raw: str             # word as OCR returned it
    line: str            # the whole OCR line the word is in
    box: tuple           # (x0, y0, x1, y1) in crop coordinates
    dist: float          # 0 when the point is inside the word box


def clean_word(w: str) -> str:
    w = w.strip(PUNCT)
    return w if any(c.isalpha() for c in w) else ''


def _rect(box):
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    return min(xs), min(ys), max(xs), max(ys)


def _dist(rect, x, y):
    dx = max(rect[0] - x, 0, x - rect[2])
    dy = max(rect[1] - y, 0, y - rect[3])
    return math.hypot(dx, dy)


def split_line_fallback(text, box):
    """Used only if the OCR returns no word boxes: spread the words over the line box by character count."""
    x0, y0, x1, y1 = _rect(box)
    words = text.split()
    if not words:
        return []
    total = sum(len(w) for w in words) + max(0, len(words) - 1)
    out, pos = [], 0
    for w in words:
        a = x0 + (x1 - x0) * pos / total
        pos += len(w)
        b = x0 + (x1 - x0) * pos / total
        pos += 1
        out.append((w, 1.0, [[a, y0], [b, y0], [b, y1], [a, y1]]))
    return out


class Ocr:
    def __init__(self):
        from rapidocr import RapidOCR
        # limit_type=max: do not upscale a small crop to 736 px (13x slower, same text read).
        self.eng = RapidOCR(params={'Det.limit_type': 'max', 'Det.limit_side_len': 640,
                                    'Global.log_level': 'warning'})

    def words(self, img_bgr):
        """-> list of (line_text, [(word, score, box), ...])"""
        r = self.eng(img_bgr, use_cls=False, return_word_box=True)
        if r.txts is None:
            return []
        out = []
        wr = r.word_results or ()
        for i, text in enumerate(r.txts):
            ws = wr[i] if i < len(wr) else ()
            ws = [w for w in ws if w and w[2] is not None and w[0]]
            if not ws and r.boxes is not None and i < len(r.boxes):
                ws = split_line_fallback(text, r.boxes[i])
            out.append((text, ws))
        return out

    def pick(self, img_bgr, x, y, max_dist=24.0) -> Hit | None:
        best = None
        for text, ws in self.words(img_bgr):
            for w, _score, box in ws:
                cw = clean_word(w)
                if not cw:
                    continue
                rect = _rect(box)
                d = _dist(rect, x, y)
                if d <= max_dist and (best is None or d < best.dist):
                    best = Hit(cw, w, text, rect, d)
        return best


_REPEAT = re.compile(r'\b(\w+(?:\s+\w+){0,3})(?:\s+\1\b)+', re.IGNORECASE)
_TAIL_PUNCT = ' \t.,;:!?…"\'«»“”‘’()'


def collapse_repeats(text: str) -> str:
    """'a b b b b' -> 'a b'; 'x y x y' -> 'x y'. Guards against decoder loops."""
    prev = None
    while prev != text:
        prev, text = text, _REPEAT.sub(r'\1', text)
    return text


def _stem_repeat(w: str, seen: list[str]) -> bool:
    if len(w) < 4:
        return False
    lw = w.lower()
    return any(len(o) >= 4 and lw[:4] == o.lower()[:4] for o in seen)


def tidy_word_hyp(h: str, max_words: int = 3) -> str:
    """One translation hypothesis of a single source word -> a short clean variant."""
    h = h.strip().strip(_TAIL_PUNCT)
    c = collapse_repeats(h)
    if c != h:      # the decoder looped: only its first word can be trusted
        c = c.split()[0] if c.split() else ''
    h = c
    out: list[str] = []
    for w in h.split():
        if _stem_repeat(w, out):     # 'ситуация с ситуацией': the word came back, stop here
            break
        out.append(w)
        if len(out) == max_words:
            break
    while len(out) > 1 and len(out[-1]) <= 2:   # drop a dangling preposition
        out.pop()
    return ' '.join(out)


def norm_key(t: str) -> str:
    return re.sub(r'\W+', '', t.lower())


def pick_variants(hyps: list[str], limit: int = 3) -> list[str]:
    out, seen = [], set()
    for h in hyps:
        t = tidy_word_hyp(h)
        k = norm_key(t)
        if t and k not in seen:
            seen.add(k)
            out.append(t)
            if len(out) == limit:
                break
    return out


class Translator:
    """quickmt-en-ru through CTranslate2 and SentencePiece (no quickmt package needed).

    The model's config turns off automatic EOS, and quickmt appends '</s>' to every source itself.
    Without it the decoder never sees the end of the input and loops until the length limit.
    """

    def __init__(self, model_dir: str, beam: int = 2, threads: int = 4, device: str = 'cpu'):
        add_cuda_dll_dirs()
        import ctranslate2
        import sentencepiece as spm
        for f in ('model.bin', 'src.spm.model', 'tgt.spm.model'):
            if not os.path.exists(os.path.join(model_dir, f)):
                raise FileNotFoundError(f"{f} not found in {model_dir}; see README for the download command")
        self.tr = ctranslate2.Translator(model_dir, device=device, inter_threads=1, intra_threads=threads)
        self.src = spm.SentencePieceProcessor(model_file=os.path.join(model_dir, 'src.spm.model'))
        self.tgt = spm.SentencePieceProcessor(model_file=os.path.join(model_dir, 'tgt.spm.model'))
        self.beam = beam
        self.cache: dict = {}

    def _tok(self, text: str) -> list[str]:
        return self.src.encode(text, out_type=str) + ['</s>']

    def word(self, w: str, n: int = 1) -> list[str]:
        """Up to n distinct short translations of one word."""
        key = ('w', w, n)
        if key not in self.cache:
            k = n + 2     # a few spare hypotheses: some are dropped as repeats
            res = self.tr.translate_batch([self._tok(w)], beam_size=max(self.beam, k), num_hypotheses=k,
                                          max_decoding_length=24, disable_unk=True)
            hyps = [self.tgt.decode(h) for h in res[0].hypotheses]
            v = pick_variants(hyps, n)
            if not v and hyps and hyps[0].split():
                v = [hyps[0].split()[0].strip(_TAIL_PUNCT)]
            self._store(key, v)
        return self.cache[key]

    def line(self, text: str) -> str:
        key = ('l', text)
        if key not in self.cache:
            toks = self._tok(text)
            res = self.tr.translate_batch([toks], beam_size=self.beam, disable_unk=True,
                                          max_decoding_length=min(256, 3 * len(toks) + 16))
            self._store(key, collapse_repeats(self.tgt.decode(res[0].hypotheses[0])).strip())
        return self.cache[key]

    def _store(self, key, value):
        if len(self.cache) > 2000:
            self.cache.clear()
        self.cache[key] = value


# ---- card text helpers (pure functions, no Tk)

_TOKENS = re.compile(r'\w+|\W+')


def _stem(w: str) -> str:
    return w if len(w) <= 4 else w[:-2]


def mark_bold(text: str, variants: list[str]) -> list[tuple[str, bool]]:
    """Split a translated line into (text, bold) parts; bold = the token(s) that match the word's translation.

    Russian endings change, so a token matches when it starts with the variant minus its last two letters
    (the whole variant if it is 4 letters or shorter). The first variant that matches anything wins."""
    toks = _TOKENS.findall(text)
    for v in variants:
        words = [w for w in re.findall(r'\w+', v.lower()) if len(w) >= 3]
        hit: set[int] = set()
        for w in words:
            stem = _stem(w)
            for i, t in enumerate(toks):
                if i not in hit and t[0].isalnum() and t.lower().startswith(stem) and len(t) <= len(w) + 4:
                    hit.add(i)
                    break
        if hit:
            parts: list[tuple[str, bool]] = []
            for i, t in enumerate(toks):
                b = i in hit
                if parts and parts[-1][1] == b:
                    parts[-1] = (parts[-1][0] + t, b)
                else:
                    parts.append((t, b))
            return parts
    return [(text, False)]


def flow_layout(parts, measure, maxw):
    """Greedy word wrap of (text, bold) parts. measure(text, bold) -> width in px.
    Returns (items, width, lines); an item is (x, line_index, text, bold)."""
    words, cur = [], []
    for text, bold in parts:
        for piece in re.split(r'(\s+)', text):
            if not piece:
                continue
            if piece.isspace():
                if cur:
                    words.append(cur)
                    cur = []
            else:
                cur.append((piece, bold))
    if cur:
        words.append(cur)
    space = measure(' ', False)
    items, x, line, width = [], 0.0, 0, 0.0
    for wd in words:
        ww = sum(measure(t, b) for t, b in wd)
        if x > 0 and x + ww > maxw:
            line += 1
            x = 0.0
        px = x
        for t, b in wd:
            items.append((px, line, t, b))
            px += measure(t, b)
        x += ww + space
        width = max(width, x - space)
    return items, width, (line + 1 if words else 0)


_LATIN = lambda c: c.isalpha() and ord(c) < 0x250
_CODEY = set('{}[];=<>\\|^~')


def phrase_ok(text: str, min_words: int = 2, max_chars: int = 400) -> tuple[bool, str]:
    """Is a clipboard text worth translating? -> (ok, reason). Rejects passwords, links, code, numbers, Russian text."""
    t = ' '.join(text.split())
    if not t:
        return False, 'empty'
    if len(t) > max_chars:
        return False, 'too long'
    toks = [w for w in t.split() if any(c.isalpha() for c in w)]
    if len(toks) < min_words:
        return False, 'too few words'
    if re.match(r'(?i)(https?://|ftp://|www\.|[a-z]:\\|\\\\|/[\w.-]+/)', t) or re.search(r'\S+@\S+\.\S+', t):
        return False, 'link, path or e-mail'
    if any(len(w) >= 30 for w in t.split()):
        return False, 'long token (hash, key)'
    letters = [c for c in t if c.isalpha()]
    if not letters or sum(map(_LATIN, letters)) / len(letters) < 0.8:
        return False, 'not english'
    nonspace = [c for c in t if not c.isspace()]
    if len(letters) / len(nonspace) < 0.6:
        return False, 'mostly digits or symbols'
    if sum(c in _CODEY for c in nonspace) / len(nonspace) > 0.05:
        return False, 'looks like code'
    return True, ''


class NllbTranslator:
    """NLLB-200 (CTranslate2) with the same interface as Translator. The tokenizer comes from transformers.

    Source tokens: [eng_Latn] + text pieces + </s> (added by the tokenizer); the target is forced to start with rus_Cyrl.
    """

    def __init__(self, model_dir: str, beam: int = 2, threads: int = 4, device: str = 'cpu',
                 src_lang: str = 'eng_Latn', tgt_lang: str = 'rus_Cyrl'):
        add_cuda_dll_dirs()
        import ctranslate2
        import transformers
        if not os.path.exists(os.path.join(model_dir, 'model.bin')):
            raise FileNotFoundError(f"model.bin not found in {model_dir}; see README for the download command")
        self.tr = ctranslate2.Translator(model_dir, device=device, inter_threads=1, intra_threads=threads)
        self.tok = transformers.AutoTokenizer.from_pretrained(model_dir, src_lang=src_lang,
                                                              clean_up_tokenization_spaces=True)
        self.tgt_lang = tgt_lang
        self.beam = beam
        self.cache: dict = {}

    def _src(self, text: str) -> list[str]:
        return self.tok.convert_ids_to_tokens(self.tok.encode(text))

    def _run(self, text: str, beam: int, k: int, maxlen: int) -> list[str]:
        res = self.tr.translate_batch([self._src(text)], target_prefix=[[self.tgt_lang]], beam_size=beam,
                                      num_hypotheses=k, max_decoding_length=maxlen, disable_unk=True)
        out = []
        for h in res[0].hypotheses:
            toks = [t for t in h if t != self.tgt_lang]
            out.append(self.tok.decode(self.tok.convert_tokens_to_ids(toks), skip_special_tokens=True))
        return out

    def word(self, w: str, n: int = 1) -> list[str]:
        key = ('w', w, n)
        if key not in self.cache:
            k = n + 2
            hyps = self._run(w, max(self.beam, k), k, 24)
            v = pick_variants(hyps, n)
            if not v and hyps and hyps[0].split():
                v = [hyps[0].split()[0].strip(_TAIL_PUNCT)]
            self._store(key, v)
        return self.cache[key]

    def line(self, text: str) -> str:
        key = ('l', text)
        if key not in self.cache:
            hyp = self._run(text, self.beam, 1, min(256, 3 * len(text.split()) + 32))[0]
            self._store(key, collapse_repeats(hyp).strip())
        return self.cache[key]

    _store = Translator._store


def make_translator(model_dir: str, beam: int = 2, threads: int = 4, device: str = 'cpu'):
    """quickmt if the folder has src.spm.model, NLLB if it only has model.bin plus tokenizer files."""
    if os.path.exists(os.path.join(model_dir, 'src.spm.model')):
        return Translator(model_dir, beam, threads, device)
    return NllbTranslator(model_dir, beam, threads, device)


class StubTranslator:
    """For tests without the model."""

    def word(self, w, n=1):
        return [f'ru{i}-{w}' for i in range(1, n + 1)]

    def line(self, text):
        return f'[ru] {text}'


@dataclass
class Result:
    hit: Hit | None
    word_ru: str = ''
    line_ru: str = ''
    ms_ocr: float = 0.0
    ms_tr: float = 0.0


def lookup(ocr: Ocr, translate, img_bgr, x: float, y: float, context: bool = True, variants: int = 1) -> Result:
    t0 = time.perf_counter()
    hit = ocr.pick(img_bgr, x, y)
    t1 = time.perf_counter()
    if hit is None:
        return Result(None, ms_ocr=(t1 - t0) * 1000)
    line = re.sub(r'\s+', ' ', hit.line).strip()[:200]
    use_ctx = context and line and line.lower() != hit.word.lower() and len(line.split()) > 1
    vs = translate.word(hit.word, variants)
    line_ru = translate.line(line) if use_ctx else ''
    t2 = time.perf_counter()
    return Result(hit, ' | '.join(vs), line_ru, (t1 - t0) * 1000, (t2 - t1) * 1000)
