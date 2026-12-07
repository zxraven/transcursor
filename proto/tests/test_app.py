import os
import sys
import threading
import unittest
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src')))
import app_settings as st
import lookup as lk
import lookup_core as lc
import settings_ui as sui
import tray_app as ta


def _k(name=None, vk=None, char=None):
    return SimpleNamespace(name=name, vk=vk, char=char)


class TestHotkeysAndIcon(unittest.TestCase):
    def test_toggle_and_region_hotkeys(self):
        events = []
        hk = ta.Hotkeys(
            'ctrl+alt+t',
            lambda: events.append('toggle'),
            lambda c: events.append(('cap', c)),
            region_hotkey='ctrl+alt+r',
            on_region=lambda: events.append('region'),
            reticle_hotkey='ctrl+alt+g',
            on_reticle=lambda: events.append('reticle'),
        )
        ctrl, alt, t, r, g = _k('ctrl_l'), _k('alt_l'), _k(vk=ord('T')), _k(vk=ord('R')), _k(vk=ord('G'))

        # Toggle + auto-repeat ignored
        hk.press(ctrl)
        hk.press(alt)
        hk.press(t)
        hk.press(t)
        hk.release(t)
        # Region & reticle hotkeys
        hk.press(r)
        hk.release(r)
        hk.press(g)
        hk.release(g)
        hk.release(alt)
        hk.release(ctrl)
        self.assertEqual(events, ['toggle', 'region', 'reticle'])

        # Capture mode + Esc cancel
        hk.capturing = True
        hk.press(_k('esc'))
        hk.press(ctrl)
        hk.press(r)
        self.assertEqual(events[-2:], [('cap', None), ('cap', (frozenset({'ctrl'}), 'r'))])

    def test_make_icon_colors_and_states(self):
        off = ta.make_icon(False)
        on = ta.make_icon(True)
        loading = ta.make_icon('loading')
        err = ta.make_icon('error')
        c_off = off.getpixel((32, 32))
        c_on = on.getpixel((32, 32))
        c_load = loading.getpixel((32, 32))
        c_err = err.getpixel((32, 32))
        self.assertGreater(c_on[1], c_on[0] + 100)       # green
        self.assertLess(abs(c_off[0] - c_off[1]), 20)    # gray
        self.assertGreater(c_load[0], 200)               # yellow: high R & G, low B
        self.assertGreater(c_load[1], 160)
        self.assertLess(c_load[2], 60)
        self.assertGreater(c_err[0], c_err[1] + 100)     # red

        app = ta.App(dict(st.DEFAULTS), 1.0)
        self.assertEqual(app._icon_state(), 'loading')
        self.assertIn('загрузка', app._tooltip())
        app.mode.set()
        self.assertEqual(app._icon_state(), 'loading')   # stays yellow until models are ready
        app.ready.set()
        self.assertEqual(app._icon_state(), 'on')        # transitions to green once ready
        app.mode.clear()
        self.assertEqual(app._icon_state(), 'off')
        app.load_error = True
        self.assertEqual(app._icon_state(), 'error')
        self.assertIn('ошибка', app._tooltip())

    def test_normalize_phrase(self):
        self.assertEqual(ta.normalize_phrase('  hello   world \r\n\r\n second  line  '), 'hello world\nsecond line')


class TestWorkerAndRaceHandling(unittest.TestCase):
    def test_worker_phrase_closes_when_mode_off(self):
        cfg = dict(st.DEFAULTS)
        cfg['phrase_close_px'] = 20
        app = ta.App(cfg, 1.0)
        app.ready.set()
        app.show(app.next_seq(), 'перевод области', '', (100, 100), kind='phrase')

        positions = iter([(100, 100), (105, 100), (130, 100), (130, 100)])
        pos_state = [(100, 100)]

        def get_pos():
            try:
                pos_state[0] = next(positions)
            except StopIteration:
                app.stop.set()
            return pos_state[0]

        ta.run_worker(app, get_pos=get_pos, grab=lambda x, y: (np.zeros((10, 10, 3), np.uint8), 0, 0),
                      sleep=lambda _t: None)
        self.assertFalse(app.state['visible'])

    def test_worker_stale_lookup_does_not_overwrite_phrase(self):
        cfg = dict(st.DEFAULTS)
        cfg['dwell'] = 0.0
        app = ta.App(cfg, 1.0)
        app.ready.set()
        app.mode.set()

        class SlowOcr:
            def pick(self, _img, _x, _y):
                # Simulate clipboard phrase starting while OCR was running
                app.bump_phrase_gen()
                app.show(app.next_seq(), 'новая фраза', '', (50, 50), kind='phrase')
                return lc.Hit('hello', 'hello', 'hello world', (0, 0, 10, 10), 0.0)

        app.ocr = SlowOcr()
        app.translate = lc.StubTranslator()

        calls = [0]

        def get_pos():
            calls[0] += 1
            if calls[0] >= 3:
                app.stop.set()
            return (50, 50)

        ta.run_worker(app, get_pos=get_pos, grab=lambda x, y: (np.zeros((20, 20, 3), np.uint8), 0, 0),
                      sleep=lambda _t: None)
        self.assertEqual(app.state['kind'], 'phrase')
        self.assertEqual(app.state['tr'], 'новая фраза')


class TestGrabHelpers(unittest.TestCase):
    def test_grab_crop_and_rect_clamping(self):
        self.assertEqual(lk.crop_origin(10, 10, 200, 100, 0, 0, 800, 600), (0, 0, 200, 100))
        self.assertEqual(lk.crop_origin(790, 590, 200, 100, 0, 0, 800, 600), (600, 500, 200, 100))
        self.assertEqual(lk.crop_origin(400, 300, 200, 100, 0, 0, 800, 600), (300, 250, 200, 100))

        class FakeSct:
            monitors = [{'left': 0, 'top': 0, 'width': 800, 'height': 600}]

            def grab(self, box):
                self.last = box
                return np.zeros((box['height'], box['width'], 4), dtype=np.uint8)

        sct = FakeSct()
        img, left, top = lk.grab_crop(sct, 10, 10, 200, 100)
        self.assertEqual((left, top), (0, 0))
        self.assertEqual(img.shape, (100, 200, 3))

        reg = lk.grab_rect(sct, 750, 550, 200, 200)
        self.assertEqual(reg.shape, (50, 50, 3))
        self.assertIsNone(lk.grab_rect(sct, 900, 900, 50, 50))

    def test_reticle_active_predicate(self):
        app = ta.App(dict(st.DEFAULTS), 1.0)
        self.assertFalse(app._reticle_active())
        app.ready.set()
        self.assertFalse(app._reticle_active())
        app.mode.set()
        self.assertTrue(app._reticle_active())
        app.busy_overlay.set()
        self.assertFalse(app._reticle_active())
        app.busy_overlay.clear()
        app.show(app.next_seq(), 'фраза', '', (10, 10), kind='phrase')
        self.assertFalse(app._reticle_active())
        app.hide()
        self.assertTrue(app._reticle_active())


class TestSettingsUIValidation(unittest.TestCase):
    def test_all_spec_keys_have_labels_and_validate(self):
        for spec in st.SPEC:
            self.assertIn(spec.key, sui.LABELS, msg=f'missing Russian label for {spec.key}')
        cfg, err = sui.validate_form(dict(st.DEFAULTS))
        self.assertEqual(err, '')
        self.assertEqual(cfg, st.DEFAULTS)

    def test_rejects_duplicate_hotkeys_and_bad_color(self):
        vals = dict(st.DEFAULTS)
        vals['region_hotkey'] = vals['hotkey']
        cfg, err = sui.validate_form(vals)
        self.assertIsNone(cfg)
        self.assertIn('совпадать', err)

        vals2 = dict(st.DEFAULTS)
        vals2['background'] = 'not-a-color'
        cfg2, err2 = sui.validate_form(vals2)
        self.assertIsNone(cfg2)
        self.assertIn('Цвет фона', err2)


if __name__ == '__main__':
    unittest.main()
