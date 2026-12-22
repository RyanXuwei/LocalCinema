"""Synthetic share-page fixtures only."""
import os,sys,tempfile,unittest,json,threading,http.client
from pathlib import Path
sys.dont_write_bytecode=True
if 'localcinema-tests-' not in os.environ.get('LOCALAPPDATA',''):
    HOLDER=tempfile.TemporaryDirectory(prefix='localcinema-tests-');os.environ['LOCALAPPDATA']=HOLDER.name
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cinema import Library,make_handler,ThreadingHTTPServer

class ShareTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=os.environ['LOCALAPPDATA']);root=Path(self.tmp.name)
        config={'groups':[{'id':'default','name':'Public'},{'id':'other','name':'Other'},{'id':'secret','name':'Secret'},{'id':'site','name':'Sites','kind':'web'}],'roots':[],'tags':{},'categories':[]}
        self.lib=Library(lambda text:None,db_path=root/'share.db',config=config,playback_dir=root/'playback')
        self.lib.web_works.probe=lambda url:('allowed','','');self.lib.web_works.capture=lambda *a,**k:False
        for name,group,updated in (('alpha','default',100),('beta','default',200),('gamma','default',300),('delta','other',100),('omega','secret',100)):
            file=root/(name+'.mp4');file.write_bytes(name.encode())
            self.lib.items.append({'id':name,'title':name.title(),'updated':updated,'tags':[],'groups':[group],'episodes':[{'id':name+'-e','name':name,'path':str(file)}],'picture':str(file)})
            self.lib.media[name+'-e']=file;self.lib.pictures[name]=file
        self.lib.source_groups.add_tags('default',['show'],'alpha');self.lib.source_groups.add_tags('default',['show','private-tag'],'beta')
        self.lib.group_access.configure('secret',True,'channel-password')
        self.server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(self.lib));threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.lib.shutdown();self.tmp.cleanup()
    def raw(self,path,data=None,cookie=''):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        connection.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),{'X-Cinema-Token':self.lib.token,'Cookie':cookie})
        response=connection.getresponse();body=response.read();connection.close();return response,body
    def request(self,path,data=None,cookie=''):
        response,body=self.raw(path,data,cookie);return response.status,body
    def create(self,mode='locked',group='default',cookie='',**filters):
        status,body=self.request('/api/shares',{'action':'create','name':'Shared','mode':mode,'group':group,'filters':filters},cookie)
        self.assertEqual(status,200,body);return '/share/'+json.loads(body)['id']
    def ids(self,base):
        status,body=self.request(base+'/api/library');self.assertEqual(status,200);return [i['id'] for i in json.loads(body)['items']]
    def test_locked_share_only_serves_matching_items(self):
        base=self.create(includeTags=['show'],excludeTags=['private-tag'])
        self.assertEqual(self.ids(base),['alpha'])
        self.assertEqual(self.request(base+'/media/alpha-e'),(200,b'alpha'))
        for path in ('/media/beta-e','/poster/gamma','/media/delta-e','/poster/omega','/group-image/other'):self.assertEqual(self.request(base+path)[0],404,path)
        for data in ({'episode':'beta-e'},{'episode':'omega-e'}):self.assertEqual(self.request(base+'/api/prepare',data)[0],404)
        self.assertEqual(json.loads(self.request(base+'/api/prepare',{'episode':'alpha-e'})[1])['url'],base+'/media/alpha-e')
        for _ in range(5):self.assertEqual(json.loads(self.request(base+'/api/recommend',{'group':'default'})[1])['id'],'alpha')
        with self.lib.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM exposure').fetchone()[0],0)
        for path in ('/','/api/library'):self.assertNotIn(b'private-tag',self.request(base+path)[1])
        self.lib.source_groups.add_tags('default',['show'],'gamma');self.assertEqual(self.ids(base),['alpha','gamma'])
    def test_filters_match_the_page(self):
        self.assertEqual(self.ids(self.create(query='ALPH')),['alpha'])
        self.assertEqual(self.ids(self.create(fromTime=150,toTime=250)),['beta'])
        with self.lib.db() as db:
            db.execute("INSERT INTO favorites VALUES ('gamma',1)")
            for name,at in (('alpha',5),('beta',9)):db.execute('INSERT INTO watches VALUES (?,?,?,?,?,?,?)',(name,name,name+'-e',at,at,3,60))
        self.assertEqual(self.ids(self.create(view='favorites')),['gamma'])
        base=self.create(view='history',sort='watched');self.assertEqual(self.ids(base),['beta','alpha'])
        item=json.loads(self.request(base+'/api/library')[1])['items'][0]
        self.assertEqual((item['watchCount'],item['watchedAt'],item['progress'],item['favorite']),(0,0,None,False))
    def test_preset_share_and_page(self):
        base=self.create('preset',query='</script>"x',includeTags=['show'])
        self.assertEqual(self.ids(base),['alpha','beta','gamma','delta'])
        self.assertEqual(self.request(base+'/media/omega-e')[0],404)
        response,page=self.raw(base+'/');self.assertEqual(response.status,200);self.assertIsNone(response.getheader('Set-Cookie'))
        self.assertIn(b'guest-mode share-mode',page);self.assertNotIn(b'</script>&quot;x',page)
        for name in ('/','/assets/web-works.js','/assets/share-pages.js','/assets/studio-layout.css','/assets/studio-navigation.js'):
            body=self.request(base+name)[1]
            for root in (b'assets',b'api',b'poster'):
                for quote in (b"'",b'"',b'`',b'('):self.assertNotIn(quote+b'/'+root+b'/',body,name)
        response,_=self.raw(base);self.assertEqual((response.status,response.getheader('Location')),(303,base+'/'))
    def test_read_only_even_for_the_owner(self):
        base=self.create();cookie='cinema_access='+self.lib.access_key
        for route,data in (('/api/favorite',{'id':'alpha','favorite':True}),('/api/tags',{'id':'alpha','tags':['x']}),('/api/shares',{'action':'list'}),('/api/shares',{'action':'create','mode':'preset','group':'default'}),('/api/groups/unlock',{'password':'channel-password'}),('/api/works/add',{'group':'site','url':'x.test'}),('/api/scan',{'x':1})):
            self.assertEqual(self.request(base+route,data,cookie)[0],403,route)
        guest='cinema_access='+self.lib.guest_key;self.assertEqual(self.request('/api/shares',{'action':'list'},guest)[0],403)
        self.assertEqual(self.request(base+'/api/watch',{'id':'alpha','episode':'alpha-e'})[0],200)
        with self.lib.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM watches').fetchone()[0],0)
    def test_revoke_and_unknown_links(self):
        base=self.create();listing=json.loads(self.request('/api/shares',{'action':'list'})[1]);self.assertEqual(len(listing['shares']),1)
        self.assertEqual(self.request('/api/shares',{'action':'delete','share':base.rsplit('/',1)[1]})[0],200)
        for path in (base+'/',base+'/api/library',base+'/media/alpha-e','/share/','/share/short/','/share/'+'x'*24+'/api/library'):self.assertEqual(self.request(path)[0],404,path)
        self.assertEqual(self.request(base+'/api/recommend',{'group':'default'})[0],404)
        for bad in ({'mode':'other','group':'default'},{'mode':'locked','group':'default','filters':{'fromTime':'x'}},{'mode':'locked','group':'default','filters':{'from':'<b>'}}):
            self.assertEqual(self.request('/api/shares',dict(bad,action='create'))[0],400)
    def test_hidden_channel_needs_unlock_and_dies_with_its_password(self):
        self.assertEqual(self.request('/api/shares',{'action':'create','mode':'locked','group':'secret'})[0],404)
        cookie='cinema_groups='+self.lib.group_access.unlock('channel-password','','peer')
        base=self.create(group='secret',cookie=cookie);self.assertEqual(self.ids(base),['omega'])
        listing=json.loads(self.request('/api/shares',{'action':'list'})[1]);self.assertEqual((listing['locked'],listing['shares']),(1,[]))
        public=self.create('preset');response,body=self.raw(public+'/api/library',cookie=cookie);self.assertNotIn(b'Omega',body)
        self.lib.group_access.configure('secret',True,'new-password');self.assertEqual(self.request(base+'/api/library')[0],404)
        self.lib.group_access.configure('default',True,'later-hidden');self.assertEqual(self.request(public+'/')[0],404)
    def test_notes_are_opt_in(self):
        self.lib.web_works.add('site','https://a.test/','A','password: 123');self.lib.refresh_web()
        self.assertNotIn(b'password: 123',self.request(self.create(group='site')+'/api/library')[1])
        share=self.lib.shares.create('With notes','locked','site',{},True);self.assertIn(b'password: 123',self.request('/share/'+share+'/api/library')[1])
    def test_converted_copies_follow_their_episode(self):
        source=self.lib.media['beta-e'].with_suffix('.mkv');source.write_bytes(b'raw');self.lib.media['beta-e']=source
        import hashlib
        stamp=source.stat();key=hashlib.sha256(f'compatible-v1|{source.resolve()}|{stamp.st_size}|{stamp.st_mtime_ns}'.encode()).hexdigest()
        self.lib.playback_dir.mkdir(exist_ok=True);(self.lib.playback_dir/(key+'.mp4')).write_bytes(b'converted');self.lib.ffmpeg='unused'
        both=self.create(includeTags=['show']);url=json.loads(self.request(both+'/api/prepare',{'episode':'beta-e'})[1])['url']
        self.assertEqual(self.request(url),(200,b'converted'));self.assertEqual(self.request('/compatible/'+key),(200,b'converted'))
        self.assertEqual(self.request(self.create(query='alpha')+'/compatible/'+key)[0],404)
    def test_proxied_visitors_need_an_access_link(self):
        def get(path,headers,data=None):
            connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
            connection.request('GET' if data is None else 'POST',path,None if data is None else json.dumps(data),dict({'X-Cinema-Token':self.lib.token},**headers))
            response=connection.getresponse();body=response.read();connection.close();return response,body
        share=self.create()
        for name in ('X-Forwarded-For','X-ARR-LOG-ID','CF-Connecting-IP'):
            proxy={name:'203.0.113.9'}
            for path in ('/','/api/library','/api/privacy','/media/alpha-e','/?access=wrong','/'+'x'*32+'/'):self.assertEqual(get(path,proxy)[0].status,403,path)
            self.assertEqual(get('/api/favorite',proxy,{'id':'alpha','favorite':True})[0].status,403)
            self.assertEqual(get(share+'/',proxy)[0].status,200);self.assertEqual(get(share+'/media/alpha-e',proxy)[1],b'alpha')
        self.assertIn('需要存取連結',get('/',proxy)[1].decode())
        for key,guest in ((self.lib.access_key,False),(self.lib.guest_key,True)):
            for link in ('/'+key,'/'+key+'/','/?access='+key):
                response,_=get(link,proxy);self.assertEqual((response.status,response.getheader('Location')),(303,'/'),link)
            self.assertEqual(get('/'+key+'/api/library',proxy)[0].status,403);self.assertEqual(get('/api/library?access='+key,proxy)[0].status,403)
            cookie=dict(proxy,Cookie=response.getheader('Set-Cookie').split(';')[0])
            page=get('/',cookie);self.assertEqual(page[0].status,200);self.assertEqual(b'guest-mode' in page[1].split(b'<head>')[0][:400],guest)
            self.assertEqual(get('/api/favorite',cookie,{'id':'alpha','favorite':True})[0].status,403 if guest else 200)
        self.assertEqual(get('/',{})[0].status,200)
    def test_restore_of_an_older_backup(self):
        with self.lib.db() as db:db.execute('DROP TABLE share_pages')
        self.lib.rescan=lambda:None;self.lib.after_restore();self.assertEqual(self.lib.shares.listing({'default'})['shares'],[])

if __name__=='__main__':unittest.main()
