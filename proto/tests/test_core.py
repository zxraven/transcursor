import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))
import lookup_core as lc


class TestWordCleaningAndEdges(unittest.TestCase):
    def test_clean_word_valid(self):
        self.assertEqual(lc.clean_word('  hello, '), 'hello')
        self.assertEqual(lc.clean_word('quasi-legislative.'), 'quasi-legislative')
        self.assertEqual(lc.clean_word('cerebrum⁵'), 'cerebrum')
        self.assertEqual(lc.clean_word('order7'), 'order')
        self.assertEqual(lc.clean_word('Cawa·'), 'Cawa')
        self.assertEqual(lc.clean_word('in'), 'in')

    def test_clean_word_rejects_noise(self):
        for bad in ('', 'a', 'x', 'へ', 'φ', 'привет', 'Ctrl+Alt+Shift+T', '12345', '24px', 'http://x.com', 'a@b.c'):
            self.assertEqual(lc.clean_word(bad), '', msg=f'should reject {bad!r}')

    def test_expand_compound_words(self):
        ws = [('rest.One', 0.99, [[0, 0], [80, 0], [80, 20], [0, 20]])]
        exp = lc._expand_compound_words(ws)
        self.assertEqual([w[0] for w in exp], ['rest', 'One'])
        self.assertLess(exp[0][2][1][0], exp[1][2][1][0])

    def test_trim_clipped_edges(self):
        ws = [
            ('ry', 1.0, [[0, 0], [18, 0], [18, 20], [0, 20]]),
            ('proliferation', 1.0, [[25, 0], [130, 0], [130, 20], [25, 20]]),
            ('outpaces', 1.0, [[140, 0], [210, 0], [210, 20], [140, 20]]),
            ('cohe', 1.0, [[520, 0], [560, 0], [560, 20], [520, 20]]),
        ]
        # Hovering on 'proliferation' trims both left and right clipped fragments
        self.assertEqual(lc.trim_clipped_edges(ws, 1, 560), 'proliferation outpaces')
        # Hovering on edge word itself keeps it
        self.assertEqual(lc.trim_clipped_edges(ws, 0, 560), 'ry proliferation outpaces')
        self.assertEqual(lc.trim_clipped_edges(ws, 3, 560), 'proliferation outpaces cohe')

    def test_join_ocr_lines(self):
        items = [
            ((10, 40, 200, 58), 'second line.'),
            ((10, 10, 200, 28), 'First hyphen-'),
            ((10, 100, 200, 118), 'New paragraph.'),
        ]
        self.assertEqual(lc.join_ocr_lines(items), 'First hyphensecond line.\nNew paragraph.')


class TestSentencesAndHyps(unittest.TestCase):
    def test_split_sentences_basic_and_abbrevs(self):
        text = 'Dr. Smith went to the U.S. yesterday. He saw e.g. 3.14 cats! Did he? Yes.'
        sents = lc.split_sentences(text)
        self.assertEqual([s for s, _ in sents], [
            'Dr. Smith went to the U.S. yesterday.',
            'He saw e.g. 3.14 cats!',
            'Did he?',
            'Yes.',
        ])
        self.assertEqual([sep for _, sep in sents], [' ', ' ', ' ', ''])

    def test_split_sentences_preserves_paragraphs(self):
        text = 'First sentence. Second sentence.\n\nThird paragraph.'
        sents = lc.split_sentences(text)
        self.assertEqual(sents, [
            ('First sentence.', ' '),
            ('Second sentence.', '\n'),
            ('Third paragraph.', ''),
        ])

    def test_match_source_case(self):
        # Uppercase source start -> uppercase translation start, internal caps preserved
        self.assertEqual(lc.match_source_case('History rarely unravels.', 'история редко раскрывается.'),
                         'История редко раскрывается.')
        # Lowercase source snippet -> lowercase translation start, proper noun inside preserved
        self.assertEqual(lc.match_source_case('for Stephanie and her mother', 'Для Стефани и её матери'),
                         'для Стефани и её матери')
        # Acronym at start stays uppercase even if source starts lowercase
        self.assertEqual(lc.match_source_case('ultrasound scan', 'УЗИ сканирование'), 'УЗИ сканирование')
        # ALL CAPS headline stays ALL CAPS
        self.assertEqual(lc.match_source_case('SYSTEM FAILURE', 'Сбой системы'), 'СБОЙ СИСТЕМЫ')

    def test_collapse_repeats_and_tidy(self):
        self.assertEqual(lc.collapse_repeats('дом дом дом'), 'дом')
        self.assertEqual(lc.collapse_repeats('в лесу в лесу тихо'), 'в лесу тихо')
        self.assertEqual(lc.tidy_word_hyp('ситуация с ситуацией'), 'ситуация')
        self.assertEqual(lc.tidy_word_hyp('слово в'), 'слово')
        self.assertEqual(lc.pick_variants(['Дом.', 'дом', 'здание', 'жилище', 'хата'], 3),
                         ['Дом', 'здание', 'жилище'])


class TestBoldAndLayout(unittest.TestCase):
    def test_mark_bold_and_aligned_fallback(self):
        parts = lc.mark_bold('в юрисдикциях, где закон', ['юрисдикция'])
        self.assertTrue(any(b and 'юрисдикциях' in t for t, b in parts))

        # When direct variant doesn't match, bold_parts uses aligned words
        parts2 = lc.bold_parts('это вызвало широкое возмущение.', 'оскорбление', aligned=['возмущение'])
        self.assertTrue(any(b and 'возмущение' in t for t, b in parts2))

        # Multi-word aligned phrase marks both words
        parts3 = lc.bold_parts('теоретические строительные леса стоят', 'scaffolds',
                               aligned=['строительные', 'леса'])
        bolded = [t.strip() for t, b in parts3 if b]
        self.assertIn('строительные', ' '.join(bolded))
        self.assertIn('леса', ' '.join(bolded))

    def test_extract_aligned_words(self):
        toks = ['▁это', '▁выз', 'вало', '▁широ', 'кое', '▁воз', 'му', 'щение', '.']
        full = [-1.0, -0.5, -0.2, -1.0, -0.2, -1.0, -0.1, -0.1, -0.1]
        mask = [-1.1, -0.6, -0.2, -1.5, -0.3, -5.0, -1.2, -0.3, -0.1]
        self.assertEqual(lc._extract_aligned_words(toks, full, mask), ['возмущение'])

    def test_flow_layout_wrap_and_newlines(self):
        measure = lambda t, b: len(t) * 10
        items, width, lines = lc.flow_layout([('hello world\nsecond line here', False)], measure, 120)
        self.assertEqual(lines, 3)
        self.assertLessEqual(width, 120)
        self.assertEqual(items[0][1], 0)
        self.assertEqual(items[2][1], 1)


class TestPhraseFilter(unittest.TestCase):
    def test_phrase_ok_cases(self):
        good = [
            'Hello world',
            'History rarely unravels in a single cataclysmic rupture.',
            'Dr. Smith tested 3 samples successfully.',
        ]
        for s in good:
            ok, why = lc.phrase_ok(s)
            self.assertTrue(ok, msg=f'{s!r} rejected: {why}')

        bad = [
            ('', 'empty'),
            ('singleword', 'too few words'),
            ('a ' * 700, 'too long'),
            ('https://example.com/foo bar', 'link, path or e-mail'),
            ('C:\\Windows\\System32\\cmd.exe test', 'link, path or e-mail'),
            ('user@example.com hello world', 'link, path or e-mail'),
            ('token abcdefghijklmnopqrstuvwxyz123456', 'long token (hash, key)'),
            ('Привет мир как дела', 'not english'),
            ('123 456 789 000 ab cd', 'mostly digits or symbols'),
            ('function calculateTotal(items) { return items[0]; }', 'looks like code'),
        ]
        for s, expected in bad:
            ok, why = lc.phrase_ok(s)
            self.assertFalse(ok, msg=f'{s!r} should be rejected')
            self.assertEqual(why, expected, msg=f'{s!r} -> {why}')


class TestLookupPipeline(unittest.TestCase):
    def test_lookup_triggers_aligner_only_on_stem_miss(self):
        class FakeOcr(lc.Ocr):
            def __init__(self):
                self.eng = None

            def words(self, _img):
                return [('provoked widespread opprobrium', [
                    ('provoked', 1.0, [[10, 10], [80, 10], [80, 30], [10, 30]]),
                    ('widespread', 1.0, [[90, 10], [180, 10], [180, 30], [90, 30]]),
                    ('opprobrium', 1.0, [[190, 10], [290, 10], [290, 30], [190, 30]]),
                ])]

        class FakeTr:
            def __init__(self):
                self.align_calls = 0

            def word(self, w, n=1):
                return ['оскорбление'] if w == 'opprobrium' else ['широкое']

            def line(self, _t):
                return 'вызвало широкое возмущение'

            def align_word_in_line(self, w, _line):
                self.align_calls += 1
                return ['возмущение']

        ocr = FakeOcr()
        tr = FakeTr()

        # Stem match succeeds -> aligner NOT called
        r1 = lc.lookup(ocr, tr, None, 120, 20, context=True, variants=1)
        self.assertEqual(r1.hit.word, 'widespread')
        self.assertEqual(tr.align_calls, 0)

        # Stem match misses -> aligner IS called
        r2 = lc.lookup(ocr, tr, None, 220, 20, context=True, variants=1)
        self.assertEqual(r2.hit.word, 'opprobrium')
        self.assertEqual(tr.align_calls, 1)
        self.assertEqual(r2.aligned, ['возмущение'])


if __name__ == '__main__':
    unittest.main()
