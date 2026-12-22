// Share pages: the owner turns the current filters into a read-only link; visitors open it under /share/<id>/.
const sharePage = (() => {
    try { return JSON.parse(document.querySelector('meta[name="localcinema-share"]')?.content || 'null') } catch { return null }
})();
if (sharePage) document.documentElement.classList.toggle('share-without-notes', !sharePage.notes);

// Runs before the first library request. A locked share is already filtered by the server.
function applySharePage() {
    if (!sharePage) return;
    const filters = sharePage.filters || {};
    if (filters.sort) $('sort').value = filters.sort;
    if (sharePage.mode !== 'preset') return;
    $('search').value = filters.query || ''; $('from').value = filters.from || ''; $('to').value = filters.to || '';
    for (const tag of filters.includeTags || []) includeTagFilters.add(tag);
    for (const tag of filters.excludeTags || []) excludeTagFilters.add(tag);
    updateTagFilterSummary();
    setView(filters.view || 'all');
}

function currentShareFilters() {
    const from = $('from').value, to = $('to').value;
    return {
        view, sort: $('sort').value, query: $('search').value.trim(), includeTags: [...includeTagFilters], excludeTags: [...excludeTagFilters], from, to,
        fromTime: from ? new Date(from + 'T00:00:00').getTime() / 1000 : null,
        toTime: to ? new Date(to + 'T23:59:59.999').getTime() / 1000 : null
    };
}

function describeShareFilters(filters) {
    const parts = [];
    if (filters.view === 'favorites') parts.push('我的最愛');
    if (filters.view === 'history') parts.push('觀看記錄');
    if (filters.query) parts.push('搜尋「' + filters.query + '」');
    if (filters.includeTags?.length) parts.push('包含標籤：' + filters.includeTags.join('、'));
    if (filters.excludeTags?.length) parts.push('排除標籤：' + filters.excludeTags.join('、'));
    if (filters.from || filters.to) parts.push('更新日期：' + (filters.from || '不限') + ' 至 ' + (filters.to || '不限'));
    return parts.join(' · ') || '未設定篩選（整個群組）';
}

function shareUrl(id) { return location.origin + '/share/' + id + '/' }

async function copyShareUrl(url) {
    let copied = false;
    try { await navigator.clipboard.writeText(url); copied = true } catch {
        // Plain HTTP pages have no clipboard API; select a field inside the open dialog instead.
        const field = document.createElement('textarea');
        field.value = url; field.className = 'shareCopyField'; $('shareDialog').append(field); field.select();
        try { copied = document.execCommand('copy') } catch { }
        field.remove();
    }
    $('shareStatus').textContent = copied ? '已複製分享連結。' : '瀏覽器不允許自動複製，請手動複製連結。';
}

async function shareRequest(data) {
    const response = await fetch('/api/shares', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cinema-Token': token }, body: JSON.stringify(data) });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(result.error || '分享頁操作失敗');
    return result;
}

function drawShareList(data) {
    const list = $('shareList');
    list.replaceChildren();
    for (const share of data.shares) {
        const row = document.createElement('li'), text = document.createElement('div'), name = document.createElement('strong'), detail = document.createElement('small');
        name.textContent = share.name;
        const mode = document.createElement('span');
        mode.className = 'shareMode'; mode.textContent = !share.active ? '已失效' : share.mode === 'locked' ? '限制內容' : '預設篩選';
        name.append(mode);
        detail.textContent = share.group + ' · ' + describeShareFilters(share.filters) + ' · ' + date(share.created) + ' 製作';
        text.append(name, detail); row.append(text);
        const actions = [['刪除', async () => {
            if (!confirm('刪除分享頁「' + share.name + '」？\n連結會立即失效，無法復原。')) return;
            try { drawShareList(await shareRequest({ action: 'delete', share: share.id })); $('shareStatus').textContent = '已刪除，連結已失效。' }
            catch (error) { $('shareStatus').textContent = error.message }
        }]];
        if (share.active) actions.unshift(['複製', () => copyShareUrl(shareUrl(share.id))], ['開啟', () => window.open(shareUrl(share.id), '_blank', 'noopener')]);
        for (const [label, action] of actions) {
            const button = document.createElement('button');
            button.type = 'button'; button.textContent = label; button.setAttribute('aria-label', label + '分享頁 ' + share.name); button.onclick = action;
            row.append(button);
        }
        list.append(row);
    }
    if (!data.shares.length) { const empty = document.createElement('li'); empty.className = 'muted'; empty.textContent = '尚未製作分享頁。'; list.append(empty) }
    $('shareHiddenCount').textContent = data.locked ? '另有 ' + data.locked + ' 個屬於未解鎖的隱藏頻道，解鎖後才會列出。' : '';
}

async function openShareDialog() {
    const group = sourceGroups.find(entry => entry.id === currentGroupId);
    if (!group) { toast('請先選擇片源群組'); return }
    const filters = currentShareFilters(), web = group.kind === 'web';
    $('shareSummary').textContent = group.name + ' · ' + describeShareFilters(filters);
    $('shareCount').textContent = '目前符合 ' + filteredCatalog().length + (web ? ' 個作品' : ' 部影片') + '，之後新增且符合條件的也會自動出現。';
    $('shareName').value = [group.name, ...filters.includeTags].join(' · ').slice(0, 60);
    $('shareNotesRow').hidden = !web; $('shareNotes').checked = false;
    $('shareForm').querySelector('input[value=locked]').checked = true;
    $('shareChannelWarning').hidden = !group.hidden;
    $('shareResult').hidden = true; $('shareStatus').textContent = '';
    $('shareForm').onsubmit = async event => {
        event.preventDefault();
        $('shareCreate').disabled = true; $('shareStatus').textContent = '';
        try {
            const mode = $('shareForm').querySelector('input[name=shareMode]:checked').value;
            const { id } = await shareRequest({ action: 'create', group: group.id, name: $('shareName').value, mode, filters, notes: web && $('shareNotes').checked });
            $('shareUrl').value = shareUrl(id); $('shareResult').hidden = false;
            await copyShareUrl(shareUrl(id));
            drawShareList(await shareRequest({ action: 'list' }));
        } catch (error) { $('shareStatus').textContent = error.message || '無法製作分享頁' }
        finally { $('shareCreate').disabled = false }
    };
    $('shareDialog').showModal();
    try { drawShareList(await shareRequest({ action: 'list' })) } catch (error) { $('shareStatus').textContent = error.message }
}

document.addEventListener('DOMContentLoaded', () => {
    if (document.documentElement.classList.contains('guest-mode')) return;
    const dialog = document.createElement('dialog');
    dialog.id = 'shareDialog'; dialog.setAttribute('aria-labelledby', 'shareHeading');
    dialog.innerHTML = `<div class="shareHeading"><h2 id="shareHeading">製作分享頁</h2><button type="button" id="shareClose" aria-label="關閉">✕</button></div>
<form id="shareForm"><p id="shareSummary"></p><p id="shareCount" class="muted"></p>
<label class="shareField">分享頁名稱（訪客看得到）<input id="shareName" maxlength="60" autocomplete="off"></label>
<fieldset><legend>訪客可以看到</legend>
<label class="shareOption"><input type="radio" name="shareMode" value="locked" checked><span><strong>只能看到篩選後的內容</strong><small>其他影片、作品與群組不會送到訪客的瀏覽器。</small></span></label>
<label class="shareOption"><input type="radio" name="shareMode" value="preset"><span><strong>只是預先套用篩選</strong><small>訪客可以清除篩選，瀏覽所有未隱藏的群組。</small></span></label></fieldset>
<label class="shareOption" id="shareNotesRow"><input type="checkbox" id="shareNotes"><span><strong>包含作品備註</strong><small>備註可能有帳號或內部資訊，預設不提供。</small></span></label>
<p id="shareChannelWarning" class="shareWarning" hidden>這是隱藏頻道：拿到連結的人不需要密碼就能觀看。更改頻道密碼後連結會失效。</p>
<div class="dialogActions"><button class="primary" id="shareCreate">製作並複製連結</button></div></form>
<div id="shareResult" hidden><input id="shareUrl" readonly aria-label="分享連結"><button type="button" id="shareCopy">複製</button></div>
<p id="shareStatus" role="status"></p>
<h3>已製作的分享頁</h3><ul id="shareList"></ul><p id="shareHiddenCount" class="muted"></p>`;
    document.body.append(dialog);
    $('shareClose').onclick = () => dialog.close();
    $('shareCopy').onclick = () => copyShareUrl($('shareUrl').value);
    $('shareUrl').onfocus = () => $('shareUrl').select();
    const button = document.createElement('button');
    button.id = 'shareCreateOpen'; button.type = 'button'; button.title = '用目前的篩選製作唯讀分享頁';
    button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="2.5"/><circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="19" r="2.5"/><path d="m8.2 10.8 7.6-4.6M8.2 13.2l7.6 4.6"/></svg>製作分享頁';
    button.onclick = openShareDialog;
    const switcher = document.querySelector('.catalogViewSwitch');
    if (switcher) switcher.before(button); else document.querySelector('.catalogFilters').append(button);
});
