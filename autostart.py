"""Optional "start with Windows" entry (v2.10.0).

The entry lives in HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, needs no
administrator rights and only affects the current Windows user. It starts the
same supervised entry as the shortcut, with --autostart so the back end loads
into the system tray and starts the service without opening a browser.
"""
import sys
from pathlib import Path

RUN_KEY=r'Software\Microsoft\Windows\CurrentVersion\Run'
VALUE_NAME='LocalCinema'

def launch_command(script,frozen=None,executable=None):
    frozen=getattr(sys,'frozen',False) if frozen is None else frozen
    program=Path(executable or sys.executable)
    if frozen:return f'"{program}" --autostart'
    windowless=program.with_name('pythonw.exe')
    if program.name.lower()=='python.exe' and windowless.is_file():program=windowless
    return f'"{program}" "{Path(script)}" --autostart'

class WindowsRunKey:
    def __init__(self,name=VALUE_NAME,key=RUN_KEY):
        import winreg
        self.winreg=winreg;self.name=name;self.key=key
    def get(self):
        try:
            with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER,self.key) as handle:
                value,_=self.winreg.QueryValueEx(handle,self.name)
                return str(value)
        except FileNotFoundError:return None
    def set(self,command):
        with self.winreg.CreateKeyEx(self.winreg.HKEY_CURRENT_USER,self.key,0,self.winreg.KEY_SET_VALUE) as handle:
            self.winreg.SetValueEx(handle,self.name,0,self.winreg.REG_SZ,command)
    def delete(self):
        try:
            with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER,self.key,0,self.winreg.KEY_SET_VALUE) as handle:
                self.winreg.DeleteValue(handle,self.name)
        except FileNotFoundError:pass

class StartupEntry:
    def __init__(self,command,registry=None):
        self.command=command;self.registry=registry
    def _registry(self):
        if self.registry is None:self.registry=WindowsRunKey()
        return self.registry
    def state(self):
        try:current=self._registry().get()
        except (ImportError,OSError):return {'available':False,'enabled':False,'current':None,'matches':False}
        return {'available':True,'enabled':current is not None,'current':current,'matches':current==self.command}
    def enable(self):self._registry().set(self.command)
    def disable(self):self._registry().delete()
    def describe(self):
        state=self.state()
        if not state['available']:return '此系統無法設定開機啟動（僅支援 Windows）。'
        if not state['enabled']:return '未設定開機啟動。'
        if not state['matches']:return '開機項目指向另一份 LocalCinema（可能是舊位置）；取消再勾選即可改為目前這份程式。'
        return '已登錄於目前使用者的開機啟動項目（登錄檔 HKCU Run，不需系統管理員權限）。'
