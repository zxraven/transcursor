import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))
import app_settings as st


class TestSettings(unittest.TestCase):
    def test_check_hotkey_valid(self):
        self.assertEqual(st.check_hotkey('Shift+Ctrl+T'), 'ctrl+shift+t')
        self.assertEqual(st.check_hotkey('alt + win + r'), 'alt+win+r')
        self.assertEqual(st.check_hotkey('F9'), 'f9')
        self.assertEqual(st.check_hotkey('f12'), 'f12')

    def test_check_hotkey_invalid(self):
        for bad in ('', 't', 'ctrl+alt', 'ctrl+a+b', 'ctrl+!'):
            with self.assertRaises(ValueError, msg=bad):
                st.check_hotkey(bad)

    def test_coerce_types(self):
        by_key = {s.key: s for s in st.SPEC}
        self.assertTrue(st.coerce(by_key['context'], 'да'))
        self.assertFalse(st.coerce(by_key['context'], 'off'))
        self.assertEqual(st.coerce(by_key['variants'], '3'), 3)
        self.assertAlmostEqual(st.coerce(by_key['dwell'], '0,15'), 0.15)
        self.assertEqual(st.coerce(by_key['background'], '#AABBCC'), '#aabbcc')
        self.assertEqual(st.coerce(by_key['device'], 'CUDA'), 'cuda')

        with self.assertRaises(ValueError):
            st.coerce(by_key['variants'], '9')
        with self.assertRaises(ValueError):
            st.coerce(by_key['background'], 'red')
        with self.assertRaises(ValueError):
            st.coerce(by_key['device'], 'tpu')

    def test_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, 'settings.ini')
            cfg = dict(st.DEFAULTS)
            cfg['hotkey'] = 'ctrl+alt+shift+t'
            cfg['region_hotkey'] = 'ctrl+alt+shift+r'
            cfg['font_size'] = 14
            cfg['verbose'] = True
            st.save(cfg, p)
            loaded, warns = st.load(p)
            self.assertEqual(warns, [])
            self.assertEqual(loaded, cfg)
            self.assertGreater(st.mtime(p), 0)

    def test_invalid_values_warn_and_default(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, 'settings.ini')
            with open(p, 'w', encoding='utf-8') as f:
                f.write('[general]\nhotkey = invalid\nvariants = 99\n[appearance]\nbackground = #xyz\n')
            cfg, warns = st.load(p)
            self.assertEqual(len(warns), 3)
            self.assertEqual(cfg['hotkey'], st.DEFAULTS['hotkey'])
            self.assertEqual(cfg['variants'], st.DEFAULTS['variants'])
            self.assertEqual(cfg['background'], st.DEFAULTS['background'])

    def test_broken_ini_returns_parse_warning(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, 'settings.ini')
            with open(p, 'w', encoding='utf-8') as f:
                f.write('not_a_section_header\nkey = val\n')
            _, warns = st.load(p)
            self.assertTrue(any(w.startswith('файл настроек не разобран') for w in warns))

    def test_ensure_file_creates_and_migrates(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, 'settings.ini')
            # First start creates file
            st.ensure_file(dict(st.DEFAULTS), p)
            self.assertTrue(os.path.exists(p))
            self.assertFalse(os.path.exists(p + '.bak'))

            # Old file missing region_hotkey triggers backup + rewrite keeping existing value
            with open(p, 'w', encoding='utf-8') as f:
                f.write('[general]\nhotkey = ctrl+shift+x\n')
            cfg, _ = st.load(p)
            st.ensure_file(cfg, p)
            self.assertTrue(os.path.exists(p + '.bak'))
            migrated, warns = st.load(p)
            self.assertEqual(warns, [])
            self.assertEqual(migrated['hotkey'], 'ctrl+shift+x')
            self.assertEqual(migrated['region_hotkey'], st.DEFAULTS['region_hotkey'])


if __name__ == '__main__':
    unittest.main()
