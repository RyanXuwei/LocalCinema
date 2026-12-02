"""Create this app's icon shortcut without changing Python file associations."""
from pathlib import Path
import subprocess
import sys
import os
import tkinter as tk
from tkinter import messagebox

def create():
    base=Path(__file__).resolve().parent
    executable=Path(sys.executable)
    if executable.name.lower()=='python.exe' and executable.with_name('pythonw.exe').is_file():
        executable=executable.with_name('pythonw.exe')
    target=base/'LocalCinema.pyw'
    icon=base/'assets'/'localcinema.ico'
    shortcut=base/'映室 LocalCinema.lnk'
    # The script is passed by name only and "Start in" is left empty, so the shortcut resolves
    # LocalCinema.pyw relative to its own folder instead of a fixed absolute path.
    subprocess.run([str(Path(os.environ['SystemRoot'])/'System32'/'cscript.exe'),'//NoLogo',str(base/'create_shortcut.vbs'),str(executable),target.name,str(shortcut),str(icon)],check=True,creationflags=0x08000000)
    return shortcut

if __name__=='__main__':
    window=tk.Tk(); window.withdraw()
    try:
        shortcut=create()
        messagebox.showinfo('啟動圖示已建立','已在程式資料夾建立「映室 LocalCinema」捷徑。\n捷徑以相對位置啟動同資料夾的程式，整個資料夾搬移後仍可使用。\n捷徑需與程式放在同一資料夾；要放到桌面請用「傳送到桌面（建立捷徑）」或釘選到工作列。')
    except Exception:
        messagebox.showerror('無法建立捷徑','請確認程式資料夾可寫入，且 Windows Script Host 可使用。未更動其他 Python 檔案圖示或個人資料。')
    finally: window.destroy()
