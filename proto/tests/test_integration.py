import concurrent.futures
import os
import sys
import time
import unittest

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))
import lookup_core as lc

_CANDIDATES = [
    os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'models', 'nllb-1.3b')),
    os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'dist', 'Transcursor', 'models', 'nllb-1.3b')),
]
MODEL_DIR = next((p for p in _CANDIDATES if os.path.exists(os.path.join(p, 'model.bin'))), _CANDIDATES[0])
HAS_MODEL = os.path.exists(os.path.join(MODEL_DIR, 'model.bin'))


def _render_lines(lines, size=(560, 150), bg=(30, 30, 30), fg=(235, 235, 235), x0=10):
    img = Image.new('RGB', size, bg)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype('C:/Windows/Fonts/tahoma.ttf', 16)
    except Exception:
        font = ImageFont.load_default()
    for i, ln in enumerate(lines):
        d.text((x0, 14 + i * 28), ln, fill=fg, font=font)
    return np.array(img)[:, :, ::-1].copy()


@unittest.skipUnless(HAS_MODEL, 'NLLB model not downloaded')
class TestIntegrationRealModels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ocr = lc.Ocr(threads=4)
        cls.tr = lc.make_translator(MODEL_DIR, beam=3, threads=4, device='auto')
        # warm up
        cls.ocr.pick(np.zeros((150, 560, 3), np.uint8), 10, 10)
        cls.tr.word('warm')

    def test_fast_ocr_speed_and_accuracy(self):
        bgr = _render_lines([
            'History rarely unravels in a single cataclysmic rupture;',
            'more often, civic norms erode through incremental concessions,',
            'euphemistic rebranding, and the normalization of institutional',
            'expedients that would once have provoked widespread opprobrium.',
        ])
        self.ocr.pick(bgr, 120, 78)   # warm up Rec session too
        t0 = time.perf_counter()
        hit = self.ocr.pick(bgr, 120, 78)
        ms = (time.perf_counter() - t0) * 1000
        self.assertIsNotNone(hit)
        self.assertEqual(hit.word.lower(), 'rebranding')
        self.assertLess(ms, 220, msg=f'two-stage OCR took {ms:.0f}ms')

    def test_read_region_multiline(self):
        bgr = _render_lines([
            'First sentence about testing.',
            'Second sentence follows here.',
        ], size=(420, 100))
        txt = self.ocr.read_region(bgr)
        self.assertIn('First sentence', txt)
        self.assertIn('Second sentence', txt)

    def test_multisentence_not_truncated(self):
        text = (
            'Stephanie was diagnosed with anencephaly long before her birth. '
            'Her mother has chosen to keep the child due to her belief as a Christian '
            'that all life should be protected.'
        )
        ru = self.tr.line(text)
        self.assertIn('Стефани', ru)
        self.assertTrue(
            any(tok in ru.lower() for tok in ('мать', 'защищ', 'христиан', 'жизн')),
            msg=f'second sentence was truncated: {ru!r}',
        )

    def test_occlusion_alignment_hard_words(self):
        cases = [
            ('opprobrium', 'that would once have provoked widespread opprobrium.', ('возмущ', 'порицан', 'недоволь')),
            ('transience', 'Yet it is precisely this transience that lends urgency.', ('мимолет', 'переход', 'быстротеч')),
            ('fostering', 'procedural fairness, fostering epistemic humility, and resisting', ('содейств', 'поощрен', 'воспит')),
            ('reframed', 'while dissent is reframed not as a legitimate corrective', ('переформ', 'переосмыс', 'перерабат')),
            ('scaffolding', 'theoretical scaffolding remains contingent upon auxiliary assumptions', ('леса', 'каркас', 'основа')),
        ]
        hits = 0
        for w, sent, expected_stems in cases:
            ru = self.tr.line(sent)
            aligned = self.tr.align_word_in_line(w, sent)
            parts = lc.bold_parts(ru.lower(), ' '.join(self.tr.word(w)).lower(), aligned)
            bold_text = ' '.join(t for t, b in parts if b)
            if any(st_ in bold_text for st_ in expected_stems):
                hits += 1
        self.assertGreaterEqual(hits, 4, msg=f'only {hits}/5 hard alignment cases matched')

    def test_concurrent_translator_access(self):
        def task(i):
            if i % 2 == 0:
                return self.tr.word('epistemic', 2)
            return self.tr.line('Hello world. How are you today?')

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(task, range(8)))
        self.assertEqual(len(results), 8)
        self.assertTrue(all(results))


if __name__ == '__main__':
    unittest.main()
