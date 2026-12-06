# Starts the tray translator without a console window (pythonw runs .pyw files).
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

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
    try:   # no console under pythonw: show the error in a window instead of failing silently
        import tkinter
        from tkinter import messagebox
        r = tkinter.Tk()
        r.withdraw()
        messagebox.showerror('Перевод слова: ошибка запуска', msg[-1800:])
    except Exception:
        pass
