# Starts the tray translator without a console window (pythonw runs .pyw files; also entry point for PyInstaller).
import os
import sys
import traceback


def _app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


HERE = _app_dir()
if not getattr(sys, 'frozen', False):
    src_dir = os.path.join(HERE, 'src')
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)

try:
    import tray_app
    tray_app.main()
except SystemExit:
    raise
except BaseException:
    msg = traceback.format_exc()
    try:
        with open(os.path.join(HERE, 'lookup_tray.log'), 'a', encoding='utf-8') as f:
            f.write(msg)
    except Exception:
        pass
    if '--check' in sys.argv:
        raise SystemExit(1)
    try:   # no console under pythonw / windowed exe: show the error in a window instead of failing silently
        import tkinter
        from tkinter import messagebox
        r = tkinter.Tk()
        r.withdraw()
        messagebox.showerror('Transcursor: ошибка запуска', msg[-1800:])
    except Exception:
        pass
