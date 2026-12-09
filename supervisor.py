"""Watchdog that keeps the LocalCinema back end running (v2.10.0).

LocalCinema.pyw starts this small supervisor first. It has no UI and imports only
the standard library, so a broken dependency in the real application cannot take
it down. The supervisor launches the real application as a child (--child) and:

- restarts the child with backoff when it ends abnormally (exit code other than 0)
  or stops sending heartbeats (hang), so the service comes back by itself;
- stops supervising when the user really quits (exit code 0) or the child reports
  missing components (FATAL_EXIT_CODE), so it never fights the user;
- writes every incident to DATA/logs/crash.log and its state to
  DATA/supervisor/state.json, which the admin window shows.

Playback records and settings live in SQLite and config.json (written atomically),
so a restart loses nothing that was already saved.
"""
import os,sys,json,time,hashlib,subprocess,traceback
from pathlib import Path

FATAL_EXIT_CODE=3
CHILD_FLAG='--child'
AUTOSTART_FLAG='--autostart'
RECOVERED_FLAG='--recovered'
NO_SUPERVISOR_FLAG='--no-supervisor'
SUPERVISOR_ENV='LOCALCINEMA_SUPERVISOR'
BACKOFF=(2,5,10,30,60)
STABLE_SECONDS=120
BURST_WINDOW=600
BURST_LIMIT=6
COOLDOWN=300
HANG_SECONDS=180
HEARTBEAT_INTERVAL=5
SLEEP_GAP=30
LOG_LIMIT=1_000_000
HISTORY_LIMIT=20

def data_dir():
    # Same rule as cinema.DATA: LOCALAPPDATA/LocalCinema, or next to the program.
    return Path(os.environ.get('LOCALAPPDATA',str(Path(__file__).resolve().parent)))/'LocalCinema'

def state_dir(data=None):
    folder=Path(data or data_dir())/'supervisor';folder.mkdir(parents=True,exist_ok=True);return folder

def log_dir(data=None):
    folder=Path(data or data_dir())/'logs';folder.mkdir(parents=True,exist_ok=True);return folder

def crash_log_path(data=None):return log_dir(data)/'crash.log'

def instance_name(data=None):
    # Matches cinema.SingleInstance so both processes share the "show window" event.
    return 'LocalCinema-'+hashlib.sha256(str(Path(data or data_dir())).casefold().encode()).hexdigest()[:24]

def read_json(path,default=None):
    try:return json.loads(Path(path).read_text('utf-8'))
    except (OSError,ValueError):return {} if default is None else default

def write_json(path,data):
    path=Path(path);temporary=path.with_name(path.name+f'.{os.getpid()}.tmp')
    for attempt in range(5):
        try:
            temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf-8')
            temporary.replace(path);return True
        except OSError:time.sleep(.05*(attempt+1))
    try:temporary.unlink(missing_ok=True)
    except OSError:pass
    return False

def append_log(text,data=None,clock=time.time):
    path=crash_log_path(data)
    try:
        if path.is_file() and path.stat().st_size>LOG_LIMIT:path.replace(path.with_name('crash.1.log'))
    except OSError:pass
    stamp=time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(clock()))
    try:
        with path.open('a',encoding='utf-8') as handle:handle.write(f'[{stamp}] {text.rstrip()}\n')
    except OSError:pass

def describe_exit(code,reason='exit'):
    if reason=='hang':return f'無回應超過 {HANG_SECONDS} 秒，已強制結束'
    if reason=='launch':return '無法啟動主程式'
    if code is None:return '未知原因'
    known={1:'程式錯誤或被強制結束',0xC0000005:'記憶體存取違規',0xC0000409:'堆疊緩衝區溢位',0xC00000FD:'堆疊溢位',0xC0000374:'堆積損毀',0xC000013A:'被 Ctrl+C／系統中止'}
    value=code&0xFFFFFFFF if code<0 else code
    label=f'0x{value:08X}' if value>255 else str(value)
    return f'結束代碼 {label}'+(f'（{known[value]}）' if value in known else '')

def restart_delay(consecutive,recent,now):
    """Seconds to wait before the next start: backoff per consecutive crash, cooldown on bursts."""
    if len([moment for moment in recent if now-moment<=BURST_WINDOW])>=BURST_LIMIT:return COOLDOWN
    return BACKOFF[min(max(consecutive,1),len(BACKOFF))-1]

def format_duration(seconds):
    seconds=max(0,int(seconds or 0))
    if seconds<60:return f'{seconds} 秒'
    if seconds<3600:return f'{seconds//60} 分鐘'
    if seconds<86400:return f'{seconds//3600} 小時 {seconds%3600//60} 分'
    return f'{seconds//86400} 天 {seconds%86400//3600} 小時'

def status_text(state,supervised,now=None):
    """One-line summary for the admin window."""
    now=time.time() if now is None else now
    if not supervised:
        text='自動復原未啟用：目前直接以主程式啟動（--no-supervisor 或 --child）。請用捷徑或 LocalCinema.pyw／LocalCinema.exe 開啟以啟用。'
    else:
        restarts=int(state.get('restarts',0))
        text='自動復原監督中'+(f' · 本次已自動重新啟動 {restarts} 次' if restarts else ' · 本次尚未發生異常')
    incidents=state.get('incidents') or []
    if incidents:
        last=incidents[-1]
        when=time.strftime('%m-%d %H:%M',time.localtime(last.get('time',now)))
        text+=f"\n最近異常：{when}，{last.get('detail') or describe_exit(last.get('code'),last.get('reason','exit'))}，已運行 {format_duration(last.get('uptime'))}"
    return text

class WindowsSignals:
    """Named kernel objects: one supervisor per data folder, and the shared show-window event."""
    def __init__(self,name):
        import ctypes
        from ctypes import wintypes
        self.ctypes=ctypes
        api=self.api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR];api.CreateMutexW.restype=wintypes.HANDLE
        api.CreateEventW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.BOOL,wintypes.LPCWSTR];api.CreateEventW.restype=wintypes.HANDLE
        api.SetEvent.argtypes=[wintypes.HANDLE];api.SetEvent.restype=wintypes.BOOL
        api.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];api.WaitForSingleObject.restype=wintypes.DWORD
        api.CloseHandle.argtypes=[wintypes.HANDLE];api.CloseHandle.restype=wintypes.BOOL
        self.event=api.CreateEventW(None,False,False,'Local\\'+name+'-show')
        self.mutex=api.CreateMutexW(None,False,'Local\\'+name+'-supervisor')
        self.primary=bool(self.mutex) and ctypes.get_last_error()!=183
    def request_show(self):
        if self.event:self.api.SetEvent(self.event)
    def wait_show(self,seconds):
        if not self.event:time.sleep(seconds);return False
        return self.api.WaitForSingleObject(self.event,int(max(0,seconds)*1000))==0
    def close(self):
        for name in ('mutex','event'):
            handle=getattr(self,name,None)
            if handle:self.api.CloseHandle(handle);setattr(self,name,None)

class Supervisor:
    def __init__(self,command,data=None,clock=time.time,popen=subprocess.Popen,wait_show=None,request_show=None,hang_seconds=HANG_SECONDS,poll_interval=1.0,env=None):
        self.command=list(command);self.data=Path(data or data_dir());self.clock=clock;self.popen=popen
        self.wait_show=wait_show or (lambda seconds:(time.sleep(seconds),False)[1]);self.request_show=request_show or (lambda:None)
        self.hang_seconds=hang_seconds;self.poll_interval=poll_interval
        self.env=dict(os.environ if env is None else env);self.env[SUPERVISOR_ENV]='1'
        folder=state_dir(self.data);self.state_path=folder/'state.json';self.heartbeat_path=folder/'heartbeat.json';self.fault_path=log_dir(self.data)/'fault.log'
        previous=read_json(self.state_path)
        self.state={'pid':os.getpid(),'startedAt':self.clock(),'status':'starting','childPid':None,'childStartedAt':None,
                    'restarts':0,'hangRestarts':0,'nextRestartAt':None,'incidents':list(previous.get('incidents') or [])[-HISTORY_LIMIT:]}
        self.save()
    def save(self):write_json(self.state_path,self.state)
    def update(self,**values):self.state.update(values);self.save()
    def launch(self,args):
        try:self.heartbeat_path.unlink(missing_ok=True)
        except OSError:pass
        kwargs={'env':self.env}
        if os.name=='nt':kwargs['creationflags']=0x00000200  # CREATE_NEW_PROCESS_GROUP: Ctrl+C in a console does not hit the child.
        return self.popen(self.command+list(args),**kwargs)
    def wait(self,child):
        """Return (exit code, 'exit'|'hang') once the child ends or stops answering."""
        last_tick=resumed=self.clock()
        while True:
            code=child.poll()
            if code is not None:return code,'exit'
            time.sleep(self.poll_interval) if self.poll_interval else None
            now=self.clock()
            if now-last_tick>SLEEP_GAP:resumed=now  # the computer slept; give the child a fresh window
            last_tick=now
            beat=read_json(self.heartbeat_path)
            if beat.get('pid')==child.pid and beat.get('state')=='running' and now-max(float(beat.get('time',0)),resumed)>self.hang_seconds:
                try:child.kill()
                except OSError:pass
                try:code=child.wait(timeout=10)
                except Exception:code=None
                return code,'hang'
    def fault_report(self):
        try:text=self.fault_path.read_text('utf-8',errors='replace').strip()
        except OSError:return ''
        return text[-6000:]
    def run(self,args):
        """Supervise until the user quits. Returns the final exit code."""
        base=[arg for arg in args if arg not in (CHILD_FLAG,RECOVERED_FLAG)];launch_args=base;consecutive=0;recent=[]
        while True:
            started=self.clock()
            try:child=self.launch(launch_args)
            except OSError as error:
                child=None;code,reason=None,'launch';append_log(f'無法啟動主程式：{error}',self.data,self.clock)
            if child is not None:
                self.update(status='running',childPid=child.pid,childStartedAt=started,nextRestartAt=None)
                code,reason=self.wait(child)
            uptime=self.clock()-started
            if reason=='exit' and code==0:
                self.update(status='stopped',childPid=None);return 0
            if reason=='exit' and code==FATAL_EXIT_CODE:
                append_log('主程式回報元件缺失，停止自動重啟；請依提示修復安裝。',self.data,self.clock)
                self.update(status='stopped-fatal',childPid=None);return code
            consecutive=1 if uptime>=STABLE_SECONDS else consecutive+1
            now=self.clock();recent=[moment for moment in recent if now-moment<=BURST_WINDOW]+[now]
            delay=restart_delay(consecutive,recent,now);detail=describe_exit(code,reason)
            incident={'time':now,'code':code,'reason':reason,'detail':detail,'uptime':round(uptime),'delay':delay}
            report=self.fault_report() if reason=='exit' else ''
            append_log(f'主程式異常結束：{detail}；已運行 {format_duration(uptime)}；{delay} 秒後自動重新啟動'
                       +('（短時間內多次異常，進入冷卻）' if delay==COOLDOWN else '')+(f'\n{report}' if report else ''),self.data,self.clock)
            self.state['incidents']=(self.state['incidents']+[incident])[-HISTORY_LIMIT:]
            self.update(status='waiting',childPid=None,nextRestartAt=now+delay)
            show=self.wait_show(delay)  # opening LocalCinema while waiting restarts right away
            self.state['restarts']+=1
            if reason=='hang':self.state['hangRestarts']+=1
            launch_args=base+[RECOVERED_FLAG]
            launch_args=[arg for arg in launch_args if arg!=AUTOSTART_FLAG]
            if show:self.request_show()

def child_command(script,args=()):
    if getattr(sys,'frozen',False):return [sys.executable,CHILD_FLAG]
    return [sys.executable,str(script),CHILD_FLAG]

def main(args,script):
    """Entry used by LocalCinema.pyw when no --child flag is present."""
    data=data_dir();data.mkdir(parents=True,exist_ok=True)
    signals=None
    if os.name=='nt':
        try:signals=WindowsSignals(instance_name(data))
        except OSError:signals=None
        if signals and not signals.primary:
            signals.request_show();signals.close();return 0  # already supervised: just bring the window forward
    command=child_command(script)
    try:
        supervisor=Supervisor(command,data,wait_show=signals.wait_show if signals else None,request_show=signals.request_show if signals else None)
        return supervisor.run(args)
    except Exception:
        append_log('監督程序發生錯誤，改為直接執行主程式：\n'+traceback.format_exc(),data)
        return subprocess.call(command+[arg for arg in args if arg!=CHILD_FLAG])
    finally:
        if signals:signals.close()

class ChildRuntime:
    """What the supervised application needs: heartbeat, session memory and crash hooks."""
    def __init__(self,argv,data=None,clock=time.time,env=None):
        env=os.environ if env is None else env
        self.data=Path(data or data_dir());self.clock=clock
        self.supervised=env.get(SUPERVISOR_ENV)=='1'
        self.autostart=AUTOSTART_FLAG in argv;self.recovered=RECOVERED_FLAG in argv
        folder=state_dir(self.data);self.heartbeat_path=folder/'heartbeat.json';self.session_path=folder/'session.json';self.state_path=folder/'state.json'
        self.last_beat=0;self.fault_handle=None
        self.previous_session=read_json(self.session_path)
        if not self.recovered:self.remember(service_running=False,window_visible=not self.autostart)
    def beat(self,state='running',force=False):
        if not self.supervised:return False
        now=self.clock()
        if not force and state=='running' and now-self.last_beat<HEARTBEAT_INTERVAL:return False
        self.last_beat=now
        return write_json(self.heartbeat_path,{'pid':os.getpid(),'time':now,'state':state})
    def remember(self,**values):
        session=read_json(self.session_path);session.update(values);session['updatedAt']=self.clock()
        write_json(self.session_path,session)
    def restore(self):
        """Session state from before the crash (only meaningful when recovered)."""
        return self.previous_session if self.recovered else {}
    def supervisor_state(self):return read_json(self.state_path)
    def status_text(self):return status_text(self.supervisor_state(),self.supervised,self.clock())
    def log_path(self):return crash_log_path(self.data)
    def log_error(self,title,error_type=None,error=None,trace=None):
        details=''.join(traceback.format_exception(error_type,error,trace)) if error_type else ''
        append_log(f'{title}（PID {os.getpid()}）\n{details}',self.data,self.clock)
    def install_crash_hooks(self):
        import threading
        try:
            import faulthandler
            self.fault_handle=(log_dir(self.data)/'fault.log').open('w',encoding='utf-8')
            faulthandler.enable(self.fault_handle,all_threads=True)
        except (OSError,RuntimeError,ValueError):self.fault_handle=None
        previous=sys.excepthook
        def excepthook(error_type,error,trace):
            if not issubclass(error_type,(KeyboardInterrupt,SystemExit)):self.log_error('主程式未處理的錯誤',error_type,error,trace)
            previous(error_type,error,trace)
        sys.excepthook=excepthook
        def thread_hook(info):
            if info.exc_type is not SystemExit:
                self.log_error(f'背景執行緒錯誤（{getattr(info.thread,"name","?")}，未中斷服務）',info.exc_type,info.exc_value,info.exc_traceback)
        threading.excepthook=thread_hook
    def report_callback(self,error_type,error,trace):
        self.log_error('後台介面錯誤（未中斷服務）',error_type,error,trace)
        traceback.print_exception(error_type,error,trace)
