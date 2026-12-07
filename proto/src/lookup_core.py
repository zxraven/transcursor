"""Word-under-cursor & region lookup core: OCR a screen crop, pick the word at the cursor, translate en->ru.

No UI and no OS hooks here, so it can be tested on any image.
OCR: RapidOCR (PP-OCR, ONNX, CPU) with two-stage single-line fast path.
Translation: NLLB-200 (CTranslate2 + HuggingFace tokenizers) or quickmt-en-ru (CTranslate2 + SentencePiece).
"""
from __future__ import annotations

import math
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field

PUNCT = ' \t\r\n.,;:!?()[]{}<>"\'«»“”‘’…„/\\|*_#@$%^&+=~`-·•—–'
_SUPERSCRIPTS = '⁰¹²³⁴⁵⁶⁷⁸⁹'
_TRAILING_FOOTNOTE = re.compile(r'^([A-Za-z]{3,})[\d' + _SUPERSCRIPTS + r']+$')
_COMPOUND_DOT = re.compile(r'^([A-Za-z]+)\.([A-Za-z]+)$')

_LATIN = lambda c: c.isalpha() and ord(c) < 0x250


def app_dir() -> str:
    """Directory where user files (settings.ini, models/, logs) live: next to the exe when frozen, else proto/."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def add_cuda_dll_dirs():
    """Windows: make the cuBLAS/cuDNN DLLs from pip packages or a frozen bundle findable."""
    if os.name != 'nt':
        return
    import glob
    import site
    dirs: list[str] = []
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', '')
        for base in (app_dir(), meipass):
            if base:
                dirs.append(base)
                dirs.append(os.path.join(base, 'cuda'))
                dirs.extend(glob.glob(os.path.join(base, 'nvidia', '*', 'bin')))
    else:
        dirs.append(os.path.join(app_dir(), 'cuda'))
    try:
        roots = list(site.getsitepackages()) + [site.getusersitepackages()]
    except Exception:
        roots = []
    for root in roots:
        dirs.extend(glob.glob(os.path.join(root, 'nvidia', '*', 'bin')))
    seen: set[str] = set()
    for d in dirs:
        if not d or d in seen or not os.path.isdir(d):
            continue
        seen.add(d)
        try:
            os.add_dll_directory(d)
        except OSError:
            pass
        path = os.environ.get('PATH', '')
        if d not in path.split(os.pathsep):
            os.environ['PATH'] = d + os.pathsep + path


@dataclass
class Hit:
    word: str            # cleaned word to translate
    raw: str             # word as OCR returned it
    line: str            # the whole OCR line the word is in (with clipped edges trimmed)
    box: tuple           # (x0, y0, x1, y1) in crop coordinates
    dist: float          # 0 when the point is inside the word box


def clean_word(w: str) -> str:
    """Extract a clean English word suitable for en->ru lookup, or '' for noise/non-Latin tokens."""
    w = w.strip(PUNCT + _SUPERSCRIPTS)
    if not w:
        return ''
    # Reject shortcut-like tokens such as Ctrl+Alt+Shift+T or paths/URLs
    if '+' in w or '/' in w or '\\' in w or '@' in w or '://' in w:
        return ''
    m = _TRAILING_FOOTNOTE.match(w)
    if m:
        w = m.group(1)
    letters = [c for c in w if c.isalpha()]
    if len(letters) < 2:
        return ''
    if sum(map(_LATIN, letters)) / len(letters) < 0.8:
        return ''
    # Reject mostly digits/symbols (e.g. "24px", "v1.2")
    if len(letters) / len(w) < 0.6:
        return ''
    return w


def _rect(box):
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    return float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))


def _dist(rect, x, y):
    dx = max(rect[0] - x, 0.0, x - rect[2])
    dy = max(rect[1] - y, 0.0, y - rect[3])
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


def _expand_compound_words(ws):
    """Split OCR-merged sentence tokens like 'rest.One' into two proportional word boxes."""
    out = []
    for w, score, box in ws:
        m = _COMPOUND_DOT.match(w.strip(PUNCT))
        if m and box is not None:
            left_w, right_w = m.group(1), m.group(2)
            x0, y0, x1, y1 = _rect(box)
            mid = x0 + (x1 - x0) * (len(left_w) + 0.5) / (len(left_w) + len(right_w) + 1)
            out.append((left_w, score, [[x0, y0], [mid, y0], [mid, y1], [x0, y1]]))
            out.append((right_w, score, [[mid, y0], [x1, y0], [x1, y1], [mid, y1]]))
        else:
            out.append((w, score, box))
    return out


def trim_clipped_edges(ws, picked_idx: int, crop_w: int, margin: float = 2.0) -> str:
    """Rebuild the OCR line dropping partial words clipped by the left/right crop boundaries.

    Never drops the hovered word itself (picked_idx). Prevents NLLB hallucinations on cut half-words.
    """
    if not ws:
        return ''
    lo, hi = 0, len(ws) - 1
    if crop_w > 0:
        if lo < picked_idx and ws[lo][2] is not None:
            x0 = _rect(ws[lo][2])[0]
            if x0 <= margin:
                lo += 1
        if hi > picked_idx and ws[hi][2] is not None:
            x1 = _rect(ws[hi][2])[2]
            if x1 >= crop_w - margin:
                hi -= 1
    return ' '.join(w[0] for w in ws[lo:hi + 1] if w[0]).strip()


def join_ocr_lines(boxes_and_texts: list[tuple[tuple[float, float, float, float], str]]) -> str:
    """Sort OCR line boxes in natural reading order and join them into clean text."""
    if not boxes_and_texts:
        return ''
    heights = [max(1.0, b[3] - b[1]) for b, _ in boxes_and_texts]
    avg_h = sorted(heights)[len(heights) // 2]

    # Sort top-to-bottom, grouping items whose vertical centers are within 0.55 * avg_h
    items = sorted(boxes_and_texts, key=lambda it: ((it[0][1] + it[0][3]) * 0.5, it[0][0]))
    rows: list[list[tuple[tuple[float, float, float, float], str]]] = []
    for it in items:
        yc = (it[0][1] + it[0][3]) * 0.5
        if rows:
            prev_yc = sum((r[0][1] + r[0][3]) * 0.5 for r in rows[-1]) / len(rows[-1])
            if abs(yc - prev_yc) <= avg_h * 0.55:
                rows[-1].append(it)
                continue
        rows.append([it])

    row_lines: list[tuple[float, float, str]] = []
    for row in rows:
        row.sort(key=lambda it: it[0][0])
        y0 = min(it[0][1] for it in row)
        y1 = max(it[0][3] for it in row)
        txt = ' '.join(it[1].strip() for it in row if it[1].strip())
        if txt:
            row_lines.append((y0, y1, txt))

    if not row_lines:
        return ''
    parts: list[str] = [row_lines[0][2]]
    for i in range(1, len(row_lines)):
        prev_y0, prev_y1, _ = row_lines[i - 1]
        cur_y0, cur_y1, cur_txt = row_lines[i]
        gap = cur_y0 - prev_y1
        line_h = max(1.0, prev_y1 - prev_y0)
        if gap > line_h * 1.1:
            parts.append('\n' + cur_txt)
        elif parts[-1].endswith('-') and len(parts[-1]) >= 2 and parts[-1][-2].isalpha():
            parts[-1] = parts[-1][:-1] + cur_txt
        else:
            parts.append(' ' + cur_txt)
    return ''.join(parts).strip()


class Ocr:
    def __init__(self, threads: int = 4):
        from rapidocr import RapidOCR
        from rapidocr.cal_rec_boxes import CalRecBoxes
        # limit_type=max: do not upscale a small crop to 736 px; intra_op_num_threads cuts CPU time ~3.5x.
        self.eng = RapidOCR(params={
            'Det.limit_type': 'max',
            'Det.limit_side_len': 640,
            'EngineConfig.onnxruntime.intra_op_num_threads': max(1, int(threads)),
            'Global.log_level': 'warning',
        })
        self._cal_boxes = CalRecBoxes()
        self._lock = threading.Lock()

    def words(self, img_bgr):
        """Full-crop OCR -> list of (line_text, [(word, score, box), ...])."""
        with self._lock:
            r = self.eng(img_bgr, use_det=True, use_cls=False, use_rec=True, return_word_box=True)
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

    def read_region(self, img_bgr) -> str:
        """OCR an arbitrary user-selected screen region and join lines in reading order."""
        with self._lock:
            r = self.eng(img_bgr, use_det=True, use_cls=False, use_rec=True, return_word_box=False)
        if r.txts is None or r.boxes is None:
            return ''
        pairs = [(_rect(box), text) for box, text in zip(r.boxes, r.txts) if text and text.strip()]
        return join_ocr_lines(pairs)

    def _pick_from_lines(self, lines, x: float, y: float, max_dist: float, crop_w: int) -> Hit | None:
        best: Hit | None = None
        for text, raw_ws in lines:
            ws = _expand_compound_words(raw_ws)
            for idx, (w, _score, box) in enumerate(ws):
                cw = clean_word(w)
                if not cw:
                    continue
                rect = _rect(box)
                d = _dist(rect, x, y)
                if d <= max_dist and (best is None or d < best.dist):
                    clean_line = trim_clipped_edges(ws, idx, crop_w) if crop_w > 0 else text
                    best = Hit(cw, w, clean_line or text, rect, d)
        return best

    def pick(self, img_bgr, x: float, y: float, max_dist: float = 24.0) -> Hit | None:
        """Two-stage fast path: run Det on crop, then Rec ONLY on line box(es) within max_dist of (x, y)."""
        w = img_bgr.shape[1] if hasattr(img_bgr, 'shape') else 0
        if not hasattr(self, 'eng') or self.eng is None:
            return self._pick_from_lines(self.words(img_bgr), x, y, max_dist, w)
        import numpy as np
        h, w = img_bgr.shape[:2]
        with self._lock:
            r_det = self.eng(img_bgr, use_det=True, use_cls=False, use_rec=False)
            if r_det.boxes is None or len(r_det.boxes) == 0:
                return None
            candidates = []
            for box in r_det.boxes:
                rect = _rect(box)
                d = _dist(rect, x, y)
                if d <= max_dist:
                    candidates.append((d, rect))
            if not candidates:
                return None
            candidates.sort(key=lambda it: it[0])

            lines = []
            for _d, (bx0, by0, bx1, by1) in candidates[:2]:
                x0 = max(0, int(math.floor(bx0)) - 2)
                y0 = max(0, int(math.floor(by0)) - 2)
                x1 = min(w, int(math.ceil(bx1)) + 2)
                y1 = min(h, int(math.ceil(by1)) + 2)
                if x1 <= x0 or y1 <= y0:
                    continue
                sub = img_bgr[y0:y1, x0:x1]
                r_rec = self.eng(sub, use_det=False, use_cls=False, use_rec=True, return_word_box=True)
                if not r_rec.txts:
                    continue
                text = r_rec.txts[0]
                quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)
                ws = ()
                if r_rec.word_results:
                    try:
                        cal = self._cal_boxes([sub], np.array([quad]), r_rec, return_single_char_box=False)
                        if cal.word_results:
                            ws = [item for item in cal.word_results[0] if item and item[2] is not None and item[0]]
                    except Exception:
                        ws = ()
                if not ws:
                    ws = split_line_fallback(text, quad)
                lines.append((text, ws))
        return self._pick_from_lines(lines, x, y, max_dist, w)


# ---- sentence splitting & hypothesis cleanup

_ABBREV = {
    'mr', 'mrs', 'ms', 'dr', 'prof', 'sr', 'jr', 'st', 'vs', 'etc', 'eg', 'ie',
    'fig', 'no', 'vol', 'pp', 'inc', 'ltd', 'corp', 'approx', 'dept', 'est',
    'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec',
}
_SENT_SPLIT = re.compile(r'(?<=[.!?…])(?:["\')\]»”]+)?\s+(?=[A-Z0-9"\'(«“])')


def split_sentences(text: str) -> list[tuple[str, str]]:
    """Split text into [(sentence, separator_after), ...] so sentence-level NMT never truncates multi-sentence input.

    Respects common abbreviations (Dr., Mr., e.g., U.S.) and preserves paragraph newlines.
    """
    paragraphs = [p.strip() for p in re.split(r'\r?\n+', text.strip()) if p.strip()]
    out: list[tuple[str, str]] = []
    for p_idx, para in enumerate(paragraphs):
        para = ' '.join(para.split())
        raw_parts = _SENT_SPLIT.split(para)
        merged: list[str] = []
        for part in raw_parts:
            if merged:
                prev = merged[-1]
                # Check if prev ends with an abbreviation or single-letter initial (e.g. "Dr.", "U.S.", "J.")
                m = re.search(r'(?:^|\s)([A-Za-z]+)\.$', prev)
                if m and (m.group(1).lower() in _ABBREV or len(m.group(1)) == 1):
                    merged[-1] = prev + ' ' + part
                    continue
                if re.search(r'(?:^|\s)(?:[A-Za-z]\.){2,}$', prev):
                    merged[-1] = prev + ' ' + part
                    continue
            merged.append(part)
        for s_idx, s in enumerate(merged):
            is_last_in_para = s_idx == len(merged) - 1
            is_last_overall = is_last_in_para and p_idx == len(paragraphs) - 1
            sep = '' if is_last_overall else ('\n' if is_last_in_para else ' ')
            out.append((s, sep))
    return out


_REPEAT = re.compile(r'\b(\w+(?:\s+\w+){0,3})(?:\s+\1\b)+', re.IGNORECASE)
_TAIL_PUNCT = ' \t.,;:!?…"\'«»“”‘’()'


def match_source_case(source: str, translated: str) -> str:
    """Adjust translated text capitalization to match the source text's casing.

    - Preserves internal capitalization (proper nouns, acronyms) produced by NMT.
    - If source is ALL CAPS (2+ letters), uppercases the translation.
    - Matches the first alphabetic character's case (upper vs lower) unless the translated
      word is an acronym (2+ leading uppercase letters like 'УЗИ' or 'США').
    """
    if not source or not translated:
        return translated
    src_letters = [c for c in source if c.isalpha()]
    if not src_letters:
        return translated
    if len(src_letters) >= 2 and all(c.isupper() for c in src_letters):
        return translated.upper()

    first_src_upper = src_letters[0].isupper()
    # Find first alphabetic character in translated text
    idx = next((i for i, c in enumerate(translated) if c.isalpha()), -1)
    if idx < 0:
        return translated
    if first_src_upper:
        if translated[idx].islower():
            return translated[:idx] + translated[idx].upper() + translated[idx + 1:]
        return translated
    # Source starts lowercase: keep acronym intact (e.g. "УЗИ", "США", "ННБ")
    if idx + 1 < len(translated) and translated[idx].isupper() and translated[idx + 1].isupper():
        return translated
    if translated[idx].isupper():
        return translated[:idx] + translated[idx].lower() + translated[idx + 1:]
    return translated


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


# ---- occlusion alignment helper (shared by NllbTranslator and Translator)

def _extract_aligned_words(tgt_tokens: list[str], full_lp: list[float], mask_lp: list[float],
                           min_score: float = 1.2) -> list[str]:
    """From per-token log-prob drops (full - masked), pick the best Russian word (and an adjacent companion if strong)."""
    words: list[tuple[str, float]] = []
    cur_text = ''
    cur_diff = 0.0
    for tok, a, b in zip(tgt_tokens, full_lp, mask_lp):
        d = a - b
        if tok.startswith('▁') or not cur_text:
            if cur_text:
                words.append((cur_text, cur_diff))
            cur_text = tok.lstrip('▁')
            cur_diff = d
        else:
            cur_text += tok
            cur_diff += d
    if cur_text:
        words.append((cur_text, cur_diff))

    cleaned = [(re.sub(r'^[\W_]+|[\W_]+$', '', w), sc) for w, sc in words]
    valid = [(i, w, sc) for i, (w, sc) in enumerate(cleaned) if len(w) >= 3 and any(c.isalpha() for c in w)]
    if not valid:
        return []
    best_i, best_w, best_sc = max(valid, key=lambda x: x[2])
    if best_sc < min_score:
        return []
    out = [best_w]
    for adj in (best_i - 1, best_i + 1):
        if 0 <= adj < len(cleaned):
            aw, asc = cleaned[adj]
            if len(aw) >= 3 and any(c.isalpha() for c in aw) and asc >= max(2.0, best_sc * 0.55):
                out.append(aw)
    return out


def _mask_word_in_line(line: str, word: str, placeholder: str = '___') -> str | None:
    m = re.search(r'(?i)(?<!\w)' + re.escape(word) + r'(?!\w)', line)
    if not m:
        idx = line.lower().find(word.lower())
        if idx < 0:
            return None
        return line[:idx] + placeholder + line[idx + len(word):]
    return line[:m.start()] + placeholder + line[m.end():]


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
        self._hyp_cache: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    def _tok(self, text: str) -> list[str]:
        return self.src.encode(text, out_type=str) + ['</s>']

    def word(self, w: str, n: int = 1) -> list[str]:
        """Up to n distinct short translations of one word."""
        key = ('w', w, n)
        with self._lock:
            if key not in self.cache:
                k = n + 2     # a few spare hypotheses: some are dropped as repeats
                res = self.tr.translate_batch([self._tok(w)], beam_size=max(self.beam, k), num_hypotheses=k,
                                              max_decoding_length=24, disable_unk=True)
                hyps = [self.tgt.decode(h) for h in res[0].hypotheses]
                v = pick_variants(hyps, n)
                if not v and hyps and hyps[0].split():
                    v = [hyps[0].split()[0].strip(_TAIL_PUNCT)]
                self._store(key, v)
            return list(self.cache[key])

    def line(self, text: str) -> str:
        key = ('l', text)
        with self._lock:
            if key not in self.cache:
                sents = split_sentences(text)
                if not sents:
                    return ''
                tok_batch = [self._tok(s) for s, _ in sents]
                maxlen = min(256, max(3 * len(t) + 16 for t in tok_batch))
                res = self.tr.translate_batch(tok_batch, beam_size=self.beam, disable_unk=True,
                                              max_decoding_length=maxlen)
                out_parts = []
                for r, (s, sep) in zip(res, sents):
                    hyp_toks = r.hypotheses[0]
                    if len(sents) == 1:
                        self._hyp_cache[text] = hyp_toks
                    tr_sent = match_source_case(s, collapse_repeats(self.tgt.decode(hyp_toks)).strip())
                    out_parts.append(tr_sent + sep)
                self._store(key, ''.join(out_parts).strip())
            return self.cache[key]

    def align_word_in_line(self, word: str, line: str) -> list[str]:
        """Find which Russian word(s) in the translated line correspond to `word` via score_batch occlusion."""
        masked = _mask_word_in_line(line, word)
        if not masked:
            return []
        with self._lock:
            hyp = self._hyp_cache.get(line)
            if not hyp:
                return []
            try:
                sc = self.tr.score_batch([self._tok(line), self._tok(masked)], [hyp, hyp])
            except Exception:
                return []
        n = len(hyp)
        return _extract_aligned_words(hyp, sc[0].log_probs[:n], sc[1].log_probs[:n])

    def _store(self, key, value):
        if len(self.cache) > 2000:
            self.cache.clear()
            self._hyp_cache.clear()
        self.cache[key] = value


class _FastNllbTokenizer:
    """Thin wrapper around HuggingFace `tokenizers` (Rust) for NLLB-200; avoids importing transformers/torch."""

    def __init__(self, json_path: str, src_lang: str):
        import tokenizers
        self._tok = tokenizers.Tokenizer.from_file(json_path)
        self.src_lang = src_lang

    def encode_src(self, text: str) -> list[str]:
        enc = self._tok.encode(text, add_special_tokens=False)
        return [self.src_lang] + enc.tokens + ['</s>']

    def decode_tgt(self, toks: list[str], tgt_lang: str) -> str:
        ids = []
        for t in toks:
            if t == tgt_lang:
                continue
            tid = self._tok.token_to_id(t)
            if tid is not None:
                ids.append(tid)
        return self._tok.decode(ids, skip_special_tokens=True)


class _TransformersNllbTokenizer:
    """Fallback wrapper if tokenizer.json is absent."""

    def __init__(self, model_dir: str, src_lang: str):
        import transformers
        self._tok = transformers.AutoTokenizer.from_pretrained(model_dir, src_lang=src_lang,
                                                               clean_up_tokenization_spaces=True)

    def encode_src(self, text: str) -> list[str]:
        return self._tok.convert_ids_to_tokens(self._tok.encode(text))

    def decode_tgt(self, toks: list[str], tgt_lang: str) -> str:
        kept = [t for t in toks if t != tgt_lang]
        return self._tok.decode(self._tok.convert_tokens_to_ids(kept), skip_special_tokens=True)


class NllbTranslator:
    """NLLB-200 (CTranslate2) with the same interface as Translator.

    Uses lightweight `tokenizers` directly when tokenizer.json is present (6x faster startup, no torch/transformers).
    Source tokens: [eng_Latn] + text pieces + </s>; the target is forced to start with rus_Cyrl.
    """

    def __init__(self, model_dir: str, beam: int = 2, threads: int = 4, device: str = 'cpu',
                 src_lang: str = 'eng_Latn', tgt_lang: str = 'rus_Cyrl'):
        add_cuda_dll_dirs()
        import ctranslate2
        if not os.path.exists(os.path.join(model_dir, 'model.bin')):
            raise FileNotFoundError(f"model.bin not found in {model_dir}; see README for the download command")
        self.tr = ctranslate2.Translator(model_dir, device=device, inter_threads=1, intra_threads=threads)
        tok_json = os.path.join(model_dir, 'tokenizer.json')
        if os.path.exists(tok_json):
            self.tok = _FastNllbTokenizer(tok_json, src_lang)
        else:
            self.tok = _TransformersNllbTokenizer(model_dir, src_lang)
        self.tgt_lang = tgt_lang
        self.beam = beam
        self.cache: dict = {}
        self._hyp_cache: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    def _run_batch(self, texts: list[str], beam: int, k: int, maxlen: int):
        srcs = [self.tok.encode_src(t) for t in texts]
        prefixes = [[self.tgt_lang]] * len(texts)
        return self.tr.translate_batch(srcs, target_prefix=prefixes, beam_size=beam,
                                       num_hypotheses=k, max_decoding_length=maxlen, disable_unk=True)

    def word(self, w: str, n: int = 1) -> list[str]:
        key = ('w', w, n)
        with self._lock:
            if key not in self.cache:
                k = n + 2
                res = self._run_batch([w], max(self.beam, k), k, 24)
                hyps = [self.tok.decode_tgt(h, self.tgt_lang) for h in res[0].hypotheses]
                v = pick_variants(hyps, n)
                if not v and hyps and hyps[0].split():
                    v = [hyps[0].split()[0].strip(_TAIL_PUNCT)]
                self._store(key, v)
            return list(self.cache[key])

    def line(self, text: str) -> str:
        key = ('l', text)
        with self._lock:
            if key not in self.cache:
                sents = split_sentences(text)
                if not sents:
                    return ''
                src_texts = [s for s, _ in sents]
                maxlen = min(256, max(3 * len(s.split()) + 32 for s in src_texts))
                res = self._run_batch(src_texts, self.beam, 1, maxlen)
                out_parts = []
                for r, (s, sep) in zip(res, sents):
                    hyp_toks = r.hypotheses[0]
                    if len(sents) == 1:
                        self._hyp_cache[text] = hyp_toks
                    decoded = self.tok.decode_tgt(hyp_toks, self.tgt_lang)
                    tr_sent = match_source_case(s, collapse_repeats(decoded).strip())
                    out_parts.append(tr_sent + sep)
                self._store(key, ''.join(out_parts).strip())
            return self.cache[key]

    def align_word_in_line(self, word: str, line: str) -> list[str]:
        """Find which Russian word(s) in the translated line correspond to `word` via ~15ms score_batch occlusion."""
        masked = _mask_word_in_line(line, word)
        if not masked:
            return []
        with self._lock:
            hyp = self._hyp_cache.get(line)
            if not hyp or len(hyp) < 2:
                return []
            try:
                sc = self.tr.score_batch([self.tok.encode_src(line), self.tok.encode_src(masked)], [hyp, hyp])
            except Exception:
                return []
        # hyp[0] is tgt_lang ('rus_Cyrl'); score_batch log_probs[1:len(hyp)] correspond to hyp[1:]
        tgt_toks = hyp[1:]
        n = len(hyp)
        return _extract_aligned_words(tgt_toks, sc[0].log_probs[1:n], sc[1].log_probs[1:n])

    _store = Translator._store


def _resolve_device(device: str) -> str:
    """When device='auto', use 'cuda' only if a CUDA GPU AND cublas64_12.dll are actually usable."""
    if device != 'auto':
        return device
    add_cuda_dll_dirs()
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() <= 0:
            return 'cpu'
    except Exception:
        return 'cpu'
    if os.name == 'nt':
        import ctypes
        try:
            ctypes.WinDLL('cublas64_12.dll')
        except OSError:
            return 'cpu'
    return 'cuda'


def make_translator(model_dir: str, beam: int = 2, threads: int = 4, device: str = 'cpu'):
    """quickmt if the folder has src.spm.model, NLLB if it only has model.bin plus tokenizer files."""
    device = _resolve_device(device)
    if os.path.exists(os.path.join(model_dir, 'src.spm.model')):
        return Translator(model_dir, beam, threads, device)
    return NllbTranslator(model_dir, beam, threads, device)


class StubTranslator:
    """For tests without the model."""

    def word(self, w, n=1):
        return [f'ru{i}-{w}' for i in range(1, n + 1)]

    def line(self, text):
        return f'[ru] {text}'


# ---- card text helpers (pure functions, no Tk)

_TOKENS = re.compile(r'\w+|\W+')


def _stem(w: str) -> str:
    return w if len(w) <= 4 else w[:-2]


def mark_bold(text: str, variants: list[str]) -> list[tuple[str, bool]]:
    """Split a translated line into (text, bold) parts; bold = the token(s) that match the word's translation.

    Russian endings change, so a token matches when it starts with the variant minus its last two letters
    (the whole variant if it is 4 letters or shorter). The first variant that matches anything wins.
    """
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


def _has_bold(parts: list[tuple[str, bool]]) -> bool:
    return any(b for _, b in parts)


def bold_parts(ctx: str, tr: str, aligned: list[str] | None = None) -> list[tuple[str, bool]]:
    """Highlight the translated word in `ctx`, falling back to occlusion-aligned words when stems differ."""
    variants = [v for v in tr.split(' | ') if v]
    if aligned:
        variants.append(' '.join(w.lower() for w in aligned if w))
    return mark_bold(ctx, variants)


def flow_layout(parts, measure, maxw):
    """Greedy word wrap of (text, bold) parts supporting explicit newlines. measure(text, bold) -> width in px.
    Returns (items, width, lines); an item is (x, line_index, text, bold)."""
    # Split into explicit paragraphs on '\n'
    paragraphs: list[list[tuple[str, bool]]] = [[]]
    for text, bold in parts:
        segs = text.split('\n')
        for idx, seg in enumerate(segs):
            if idx > 0:
                paragraphs.append([])
            if seg:
                paragraphs[-1].append((seg, bold))

    space = measure(' ', False)
    items, line, width = [], 0, 0.0
    any_content = False
    for p_idx, p_parts in enumerate(paragraphs):
        if p_idx > 0:
            line += 1
        words, cur = [], []
        for text, bold in p_parts:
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
        x = 0.0
        for wd in words:
            any_content = True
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
    return items, width, (line + 1 if any_content else 0)


_CODEY = set('{}[];=<>\\|^~')


def phrase_ok(text: str, min_words: int = 2, max_chars: int = 1200) -> tuple[bool, str]:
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


@dataclass
class Result:
    hit: Hit | None
    word_ru: str = ''
    line_ru: str = ''
    ms_ocr: float = 0.0
    ms_tr: float = 0.0
    aligned: list[str] = field(default_factory=list)


def lookup(ocr: Ocr, translate, img_bgr, x: float, y: float, context: bool = True, variants: int = 1,
           align: bool = True) -> Result:
    t0 = time.perf_counter()
    hit = ocr.pick(img_bgr, x, y)
    t1 = time.perf_counter()
    if hit is None:
        return Result(None, ms_ocr=(t1 - t0) * 1000)
    line = re.sub(r'\s+', ' ', hit.line).strip()[:200]
    use_ctx = context and line and line.lower() != hit.word.lower() and len(line.split()) > 1
    vs = translate.word(hit.word, variants)
    line_ru = translate.line(line) if use_ctx else ''
    aligned: list[str] = []
    if use_ctx and line_ru and align:
        if not _has_bold(mark_bold(line_ru.lower(), [v.lower() for v in vs])):
            aligner = getattr(translate, 'align_word_in_line', None)
            if callable(aligner):
                aligned = aligner(hit.word, line)
    t2 = time.perf_counter()
    return Result(hit, ' | '.join(vs), line_ru, (t1 - t0) * 1000, (t2 - t1) * 1000, aligned)
