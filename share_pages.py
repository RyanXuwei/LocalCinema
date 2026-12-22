"""Read-only share pages made from the owner's current filters, served under /share/<id>/.

mode 'locked': the server only ever returns items matching the saved filters.
mode 'preset': the filters are applied when the page opens, but visitors may change or clear them.
The path (not a cookie) selects the share, so a share page never changes the browser's owner or guest role.
"""
import html,json,math,re,secrets,time
from group_access import visible_payload
from source_groups import DEFAULT_GROUP

SHARE_PATH=re.compile(r'/share/([A-Za-z0-9_-]{20,64})(/.*)?')
ROOT_URLS=re.compile(rb'(?<=["\'`(])/(?=(?:assets|api|poster|media|compatible|group-image|site-logo)/)')
MODES=('locked','preset')
VIEWS=('all','favorites','history')
SORTS=('random','watched','new','old','az','za')
MAX_SHARES=200
MISSING_PAGE='<!DOCTYPE html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>分享頁已失效</title><body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#171c18;color:#eeeadf;font-family:sans-serif;text-align:center"><div><h1 style="font-weight:400">分享頁已失效</h1><p>這個連結不存在，或已被擁有者撤銷。</p></div></body></html>'.encode('utf-8')

def _tags(value):
    if not isinstance(value,list):return []
    return list(dict.fromkeys(str(tag).strip()[:60] for tag in value if str(tag).strip()))[:100]

def _stamp(value):
    if value is None or isinstance(value,bool):return None
    value=float(value)
    if not math.isfinite(value):raise ValueError('日期格式錯誤。')
    return value

def _date(value):
    value=str(value or '')
    if value and not re.fullmatch(r'\d{4,6}-\d\d-\d\d',value):raise ValueError('日期格式錯誤。')
    return value

def clean_filters(raw):
    raw=raw if isinstance(raw,dict) else {}
    view=raw.get('view','all');sort=raw.get('sort','random')
    # Dates are kept as typed for the form, and as timestamps in the owner's time zone for the server.
    return {'view':view if view in VIEWS else 'all','sort':sort if sort in SORTS else 'random','query':str(raw.get('query') or '')[:200],
            'includeTags':_tags(raw.get('includeTags')),'excludeTags':_tags(raw.get('excludeTags')),
            'from':_date(raw.get('from')),'to':_date(raw.get('to')),'fromTime':_stamp(raw.get('fromTime')),'toTime':_stamp(raw.get('toTime'))}

class SharePages:
    def __init__(self,lib):
        self.lib=lib;self.ensure_table()
    def ensure_table(self):
        """Also called after a restore, since older backups have no such table."""
        with self.lib.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS share_pages(id TEXT PRIMARY KEY, name TEXT NOT NULL, mode TEXT NOT NULL, group_id TEXT NOT NULL,
                access_revision TEXT NOT NULL DEFAULT '', filters TEXT NOT NULL, include_notes INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)''')
    def _rows(self,share_id=None):
        with self.lib.db() as db:
            rows=db.execute('SELECT id,name,mode,group_id,access_revision,filters,include_notes,created FROM share_pages'+(' WHERE id=?' if share_id else '')+' ORDER BY created DESC,id',(share_id,) if share_id else ()).fetchall()
        return [{'id':r[0],'name':r[1],'mode':r[2],'group':r[3],'revision':r[4],'filters':json.loads(r[5]),'notes':bool(r[6]),'created':r[7]} for r in rows]
    def _group(self,group_id):
        return next((group for group in self.lib.config['groups'] if group['id']==group_id),None)
    def active(self,share):
        """A share dies with its group, and when a channel is hidden or its password changes afterwards."""
        group=self._group(share['group'])
        if group is None:return False
        return not group.get('hidden') or bool(share['revision']) and share['revision']==group.get('access_revision')
    def create(self,name,mode,group_id,filters,notes=False):
        if mode not in MODES:raise ValueError('分享方式不正確。')
        group=self.lib.source_groups.get(group_id);filters=clean_filters(filters)
        name=' '.join(str(name or '').split())[:60] or group['name']
        if len(self._rows())>=MAX_SHARES:raise ValueError(f'分享頁最多 {MAX_SHARES} 個，請先刪除不用的分享頁。')
        share_id=secrets.token_urlsafe(18)
        revision=str(group.get('access_revision') or '') if group.get('hidden') else ''
        with self.lib.db() as db:
            db.execute('INSERT INTO share_pages VALUES (?,?,?,?,?,?,?,?)',(share_id,name,mode,group_id,revision,json.dumps(filters,ensure_ascii=False),int(bool(notes)),time.time()))
        return share_id
    def delete(self,share_id):
        with self.lib.db() as db:return db.execute('DELETE FROM share_pages WHERE id=?',(share_id,)).rowcount>0
    def find(self,share_id):
        """The share for a visitor's link, or None when it was revoked or is no longer valid."""
        with self.lib.lock:
            share=next(iter(self._rows(share_id)),None)
            return share if share and self.active(share) else None
    def manageable(self,allowed):
        """Shares the owner may list and revoke here; those of still locked channels stay out of sight."""
        return [share for share in self._rows() if share['group'] in allowed or self._group(share['group']) is None]
    def listing(self,allowed):
        with self.lib.lock:
            shares=self.manageable(allowed);total=len(self._rows())
            return {'locked':total-len(shares),'shares':[{'id':s['id'],'name':s['name'],'mode':s['mode'],'group':(self._group(s['group']) or {'name':'已刪除的群組'})['name'],
                    'filters':s['filters'],'notes':s['notes'],'created':s['created'],'active':self.active(s)} for s in shares]}
    def allowed_groups(self,share):
        if share['mode']=='locked':return {share['group']}
        return {group['id'] for group in self.lib.config['groups'] if not group.get('hidden')}|{share['group']}
    def items(self,share):
        """Library items the visitor may reach; mirrors filterPlaybackItems in assets/playback-modes.js."""
        allowed=self.allowed_groups(share)
        with self.lib.lock:
            items=[item for item in self.lib.items if allowed.intersection(item.get('groups',[DEFAULT_GROUP]))]
            if share['mode']!='locked':return items
            wanted=share['filters'];query=wanted['query'].lower();include=set(wanted['includeTags']);exclude=set(wanted['excludeTags'])
            if wanted['view']!='all' or wanted['sort']=='watched':favorites,watches,_,_=self.lib.state()
            result=[]
            for item in items:
                tags=self.lib.source_groups.item_tags(share['group'],item['id'])
                if wanted['view']=='favorites' and item['id'] not in favorites:continue
                if wanted['view']=='history' and item['id'] not in watches:continue
                if query not in ' '.join([item['title'],item.get('url') or '',item.get('notes') or '',*tags]).lower():continue
                if include and not include.intersection(tags) or exclude.intersection(tags):continue
                if wanted['fromTime'] is not None and item['updated']<wanted['fromTime']:continue
                if wanted['toTime'] is not None and item['updated']>wanted['toTime']:continue
                result.append(item)
            # Watch times are not sent to visitors, so this order has to be prepared here.
            if wanted['sort']=='watched':result.sort(key=lambda item:-watches.get(item['id'],(0,0))[1])
            return result
    def may_read(self,share,key,episode=False):
        return any(any(e['id']==key for e in item['episodes']) if episode else item['id']==key for item in self.items(share))
    def payload(self,share):
        with self.lib.lock:
            data=visible_payload(self.lib,self.allowed_groups(share));order={item['id']:index for index,item in enumerate(self.items(share))}
        items=sorted((item for item in data['items'] if item['id'] in order),key=lambda item:order[item['id']])
        for item in items:
            if not share['notes'] and 'notes' in item:item['notes']=''
            if share['mode']=='locked':item.update(favorite=False,watchCount=0,watchedAt=0,progress=None)
        data['items']=items;data['channelsUnlocked']=False
        data['groupTags']={group:{key:tags for key,tags in entries.items() if key in order} for group,entries in data['groupTags'].items()}
        if share['mode']=='locked':
            data['groupCategories']={group:sorted({tag for tags in entries.values() for tag in tags}) for group,entries in data['groupTags'].items()}
            for group in data['groups']:group['count']=len(items)
        for group in data['groups']:group['image']=self.base(share)+group['image']
        data['privacy']=self.privacy(share,data['privacy'])
        return data
    def privacy(self,share,state):
        return dict(state,siteLogo=self.base(share)+state['siteLogo'] if state['siteLogo'] else '')
    @staticmethod
    def base(share):return '/share/'+share['id']
    def rewrite(self,share,content):
        """Point the page's and scripts' root URLs below /share/<id>, so one path covers everything a visitor loads."""
        return ROOT_URLS.sub(self.base(share).encode()+b'/',content)
    def page(self,share,content):
        # A locked share does not reveal its filters: excluded tag names may be private.
        info={'name':share['name'],'mode':share['mode'],'group':share['group'],'notes':share['notes'],'filters':share['filters'] if share['mode']=='preset' else {'sort':share['filters']['sort']}}
        meta='<meta name="robots" content="noindex,nofollow"><meta name="localcinema-share" content="'+html.escape(json.dumps(info,ensure_ascii=False))+'">'
        return self.rewrite(share,content).replace(b'<meta charset=',meta.encode('utf-8')+b'<meta charset=',1)
