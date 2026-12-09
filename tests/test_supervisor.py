"""Synthetic tests for the v2.10.0 watchdog and Windows startup entry. No real data or registry is touched."""
import os,sys,json,time,tempfile,unittest,subprocess
from pathlib import Path
sys.dont_write_bytecode=True
TEST_HOME=tempfile.TemporaryDirectory(prefix='localcinema-supervisor-tests-')
os.environ['LOCALAPPDATA']=TEST_HOME.name
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import supervisor
from supervisor import Supervisor,ChildRuntime,restart_delay,status_text,describe_exit,BACKOFF,COOLDOWN,BURST_LIMIT,FATAL_EXIT_CODE,RECOVERED_FLAG,AUTOSTART_FLAG
from autostart import StartupEntry,launch_command

class FakeChild:
    def __init__(self,pid,code,polls=1):self.pid=pid;self.code=code;self.polls=polls;self.killed=False
    def poll(self):
        if self.killed:return 1
        self.polls-=1
        return self.code if self.polls<=0 else None
    def kill(self):self.killed=True
    def wait(self,timeout=None):return 1

class FakeClock:
    def __init__(self):self.now=1_000_000.0
    def __call__(self):return self.now

class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=TEST_HOME.name);self.data=Path(self.tmp.name)
        self.clock=FakeClock();self.launches=[];self.waits=[]
    def tearDown(self):self.tmp.cleanup()
    def make(self,codes,uptime=1,**kwargs):
        codes=list(codes)
        def popen(command,**options):
            self.launches.append((command,options['env'].get(supervisor.SUPERVISOR_ENV)))
            self.clock.now+=uptime
            return FakeChild(1000+len(self.launches),codes.pop(0))
        def wait_show(seconds):self.waits.append(seconds);self.clock.now+=seconds;return False
        return Supervisor(['child'],self.data,clock=self.clock,popen=popen,wait_show=wait_show,poll_interval=0,**kwargs)
    def state(self):return json.loads((self.data/'supervisor'/'state.json').read_text('utf-8'))

    def test_restart_delay_backoff_and_cooldown(self):
        self.assertEqual([restart_delay(n,[0],0) for n in range(1,8)],[2,5,10,30,60,60,60])
        self.assertEqual(restart_delay(1,[0]*BURST_LIMIT,1),COOLDOWN)
        self.assertEqual(restart_delay(1,[0]*BURST_LIMIT,10_000),BACKOFF[0])

    def test_crash_restarts_with_recovered_flag_until_normal_exit(self):
        result=self.make([1,0xC0000005,0]).run([AUTOSTART_FLAG])
        self.assertEqual(result,0)
        self.assertEqual([command for command,_ in self.launches],[['child',AUTOSTART_FLAG],['child',RECOVERED_FLAG],['child',RECOVERED_FLAG]])
        self.assertTrue(all(env=='1' for _,env in self.launches))
        self.assertEqual(self.waits,[2,5])
        state=self.state();self.assertEqual(state['restarts'],2);self.assertEqual(state['status'],'stopped')
        self.assertEqual([item['code'] for item in state['incidents']],[1,0xC0000005])
        log=(self.data/'logs'/'crash.log').read_text('utf-8')
        self.assertIn('記憶體存取違規',log);self.assertIn('自動重新啟動',log)

    def test_normal_exit_is_never_restarted(self):
        self.assertEqual(self.make([0]).run([]),0);self.assertEqual(len(self.launches),1);self.assertEqual(self.waits,[])
        self.assertFalse((self.data/'logs'/'crash.log').exists())

    def test_fatal_code_stops_supervision(self):
        self.assertEqual(self.make([FATAL_EXIT_CODE]).run([]),FATAL_EXIT_CODE)
        self.assertEqual(len(self.launches),1);self.assertEqual(self.state()['status'],'stopped-fatal')

    def test_stable_run_resets_backoff(self):
        self.make([1,1,0],uptime=supervisor.STABLE_SECONDS+5).run([])
        self.assertEqual(self.waits,[2,2])

    def test_rapid_crash_loop_enters_cooldown(self):
        self.make([1]*BURST_LIMIT+[0]).run([])
        self.assertEqual(self.waits[-1],COOLDOWN);self.assertEqual(self.waits[:5],list(BACKOFF))

    def test_hang_is_killed_and_restarted(self):
        heartbeat=self.data/'supervisor'/'heartbeat.json';children=[]
        def popen(command,**options):
            child=FakeChild(4242,None,polls=10**9) if not children else FakeChild(4343,0)
            children.append(child)
            if len(children)==1:
                heartbeat.parent.mkdir(parents=True,exist_ok=True)
                heartbeat.write_text(json.dumps({'pid':4242,'time':self.clock.now,'state':'running'}),'utf-8')
            return child
        ticks=iter(range(10**6))
        def clock():
            # Advance 10 s per call while the hung child is supervised.
            return 1_000_000.0+10*next(ticks)
        sup=Supervisor(['child'],self.data,clock=clock,popen=popen,wait_show=lambda seconds:False,poll_interval=0,hang_seconds=60)
        self.clock.now=1_000_000.0
        self.assertEqual(sup.run([]),0)
        self.assertTrue(children[0].killed)
        state=self.state();self.assertEqual(state['hangRestarts'],1);self.assertEqual(state['incidents'][-1]['reason'],'hang')

    def test_exiting_heartbeat_is_not_treated_as_hang(self):
        heartbeat=self.data/'supervisor'/'heartbeat.json';heartbeat.parent.mkdir(parents=True,exist_ok=True)
        heartbeat.write_text(json.dumps({'pid':7,'time':0,'state':'exiting'}),'utf-8')
        sup=Supervisor(['child'],self.data,clock=self.clock,popen=None,poll_interval=0,hang_seconds=1)
        child=FakeChild(7,0,polls=3)
        self.assertEqual(sup.wait(child),(0,'exit'));self.assertFalse(child.killed)

    def test_status_text(self):
        self.assertIn('自動復原未啟用',status_text({},False,0))
        text=status_text({'restarts':2,'incidents':[{'time':0,'code':1,'reason':'exit','uptime':90}]},True,0)
        self.assertIn('已自動重新啟動 2 次',text);self.assertIn('程式錯誤或被強制結束',text);self.assertIn('1 分鐘',text)
        self.assertIn('0xC0000005',describe_exit(0xC0000005));self.assertIn('0xC0000005',describe_exit(-1073741819))

class ChildRuntimeTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory(dir=TEST_HOME.name);self.data=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_session_survives_crash_and_resets_on_normal_start(self):
        first=ChildRuntime([],self.data,env={supervisor.SUPERVISOR_ENV:'1'})
        first.remember(service_running=True,window_visible=False)
        recovered=ChildRuntime([RECOVERED_FLAG],self.data,env={supervisor.SUPERVISOR_ENV:'1'})
        self.assertTrue(recovered.recovered);self.assertEqual(recovered.restore()['service_running'],True);self.assertFalse(recovered.restore()['window_visible'])
        fresh=ChildRuntime([],self.data,env={})
        self.assertEqual(fresh.restore(),{});self.assertFalse(supervisor.read_json(self.data/'supervisor'/'session.json')['service_running'])
        booted=ChildRuntime([AUTOSTART_FLAG],self.data,env={})
        self.assertTrue(booted.autostart);self.assertFalse(supervisor.read_json(self.data/'supervisor'/'session.json')['window_visible'])
    def test_heartbeat_only_when_supervised_and_throttled(self):
        clock=FakeClock()
        alone=ChildRuntime([],self.data,clock=clock,env={});self.assertFalse(alone.beat())
        runtime=ChildRuntime([],self.data,clock=clock,env={supervisor.SUPERVISOR_ENV:'1'})
        self.assertTrue(runtime.beat());self.assertFalse(runtime.beat())
        clock.now+=supervisor.HEARTBEAT_INTERVAL;self.assertTrue(runtime.beat())
        self.assertTrue(runtime.beat('exiting'))
        beat=supervisor.read_json(self.data/'supervisor'/'heartbeat.json')
        self.assertEqual(beat['pid'],os.getpid());self.assertEqual(beat['state'],'exiting')

class StartupEntryTests(unittest.TestCase):
    class Registry:
        def __init__(self,value=None):self.value=value
        def get(self):return self.value
        def set(self,command):self.value=command
        def delete(self):self.value=None
    def test_enable_disable_and_stale_entry(self):
        registry=self.Registry();entry=StartupEntry('"app.exe" --autostart',registry)
        self.assertFalse(entry.state()['enabled']);self.assertIn('未設定',entry.describe())
        entry.enable();self.assertEqual(registry.value,'"app.exe" --autostart');self.assertTrue(entry.state()['matches'])
        registry.value='"old\\app.exe" --autostart';self.assertFalse(entry.state()['matches']);self.assertIn('另一份',entry.describe())
        entry.disable();self.assertIsNone(registry.value)
    def test_launch_command(self):
        self.assertEqual(launch_command('x.pyw',frozen=True,executable=r'C:\Apps\LocalCinema\LocalCinema.exe'),'"C:\\Apps\\LocalCinema\\LocalCinema.exe" --autostart')
        script=Path(r'E:\Synthetic\LocalCinema.pyw')
        command=launch_command(script,frozen=False,executable=r'C:\Python\pythonw.exe')
        self.assertEqual(command,f'"C:\\Python\\pythonw.exe" "{script}" --autostart')
    @unittest.skipUnless(os.name=='nt','Windows registry')
    def test_real_registry_roundtrip_in_isolated_key(self):
        from autostart import WindowsRunKey
        import winreg
        key=r'Software\LocalCinemaSyntheticTest'
        registry=WindowsRunKey('Synthetic',key)
        try:
            entry=StartupEntry('"synthetic.exe" --autostart',registry)
            entry.enable();self.assertTrue(entry.state()['matches']);entry.disable();self.assertFalse(entry.state()['enabled'])
        finally:
            try:winreg.DeleteKey(winreg.HKEY_CURRENT_USER,key)
            except OSError:pass

class RealProcessTests(unittest.TestCase):
    """Runs the real supervisor loop against a synthetic child that crashes once, then quits normally."""
    def test_real_child_crash_then_exit(self):
        with tempfile.TemporaryDirectory(dir=TEST_HOME.name) as folder:
            data=Path(folder);marker=data/'count.txt'
            script=data/'child.py'
            script.write_text('import sys,os\nfrom pathlib import Path\np=Path(sys.argv[1])\nn=int(p.read_text()) if p.exists() else 0\np.write_text(str(n+1))\n'
                              'assert os.environ.get("LOCALCINEMA_SUPERVISOR")=="1"\nsys.exit(0 if "--recovered" in sys.argv else 7)\n','utf-8')
            sup=Supervisor([sys.executable,str(script),str(marker)],data,wait_show=lambda seconds:False,poll_interval=.05)
            self.assertEqual(sup.run([]),0)
            self.assertEqual(marker.read_text(),'2')
            self.assertIn('結束代碼 7',(data/'logs'/'crash.log').read_text('utf-8'))

if __name__=='__main__':unittest.main()
