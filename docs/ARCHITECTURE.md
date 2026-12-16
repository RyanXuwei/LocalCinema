# 架構

## 元件與責任

| 檔案 | 責任 |
|---|---|
| LocalCinema.pyw | 入口：預設交給 supervisor；--child／--no-supervisor 才載入主程式；元件缺失修復引導（結束代碼 3）、隔離 self-test |
| supervisor.py | 監督程序（無 UI、只用標準函式庫）：啟動 --child、異常／無回應重新啟動與退避、crash.log、state.json；ChildRuntime 提供心跳、session 記憶與錯誤掛鉤 |
| autostart.py | 「跟隨 Windows 啟動」：HKCU Run 值 LocalCinema 的讀寫與指令組成 |
| cinema.py | Tk 後台、系統列、單一執行、掃描、SQLite、HTTP API、串流、轉檔與操作視窗 |
| source_groups.py | 群組 CRUD／排序／目錄歸屬、分類與群組影片標籤、代表圖、管理視窗 |
| group_access.py | 密碼雜湊、瀏覽器解鎖 session、群組可見範圍與媒體讀取判斷 |
| operation_progress.py | 最新進度快照、作業階段與 FFmpeg 進度解析 |
| playback_storage.py | 可選快取目錄、二次驗證搬移、空間統計與低空間停止轉檔 |
| conversion_store.py | 人工確認、MP4 副本驗證、原檔回收、持久識別別名 |
| db_backup.py | 資料庫與設定備份、定期排程、保留清理、還原前安全備份與檔名確認還原 |
| site_branding.py | 自訂網站標題與商標、伺服器端頁面替換、後台「網站外觀」分頁（含隱藏署名開關） |
| web_works.py | 作品網址資料表、網址驗證、嵌入政策檢查、Edge／Chrome 無頭快照佇列 |
| source_help.py | 目錄／平鋪片單圖解視窗 |
| index.html | 前端完整 UI、播放器、Short、隱蔽與群組選擇 |
| assets/catalog-pagination.js | 穩定亂數排序及分頁 |
| assets/playback-modes.js | 共用篩選與自動續集／隨機互斥模式 |
| assets/short-queue.js | Short 篩選片單及亂數佇列 |
| assets/interaction-controls.js | Banner 歷史、定時間隔、拖曳等互動工具 |
| assets/studio-layout.css | prototype 對齊的視覺與響應式版面 |
| assets/web-works.js／web-works.css | 作品群組卡片裝飾、iframe 作品檢視器、新增／編輯／刪除與 Short 快照卡 |
| assets/studio-navigation.js | 重用原控制項的側邊／底部導覽 |
| version.py | 版本號 |

## 執行流程

Tk 主執行緒維護後台與視窗狀態；HTTP 使用 ThreadingHTTPServer；掃描、轉檔與批次保存使用背景執行緒。透過 lock 與 queue 傳遞結果，不在背景執行緒直接操作 Tk 控件。

掃描原始 roots → 檢查一層內容與平鋪優先 → 合併相同來源的群組歸屬 → 套用 media_replacements → 建立媒體／圖片索引 → 補封面 → 可選背景預轉。

前端每 5 秒取得片庫與狀態；隱蔽另有同步。群組切換會關閉當前播放／Short、清除篩選與 Banner 歷史，再在所選群組建立片單。標籤由 groupCategories／groupTags 覆蓋成目前群組的值。

HTTP 請求先經 Host／Origin／LAN admission，再依群組 session 判斷。`visible_payload` 過濾前端片單與群組資料；媒體、封面、prepare、recommend 與寫入操作另有存取檢查。

## 開機啟動與自動復原（v2.10.0）

程序結構：捷徑／開機啟動 → `LocalCinema.pyw`（或 EXE）→ supervisor（命名 mutex `<instance>-supervisor`，與主程式共用 `<instance>-show` 事件）→ 子程序 `--child`（環境變數 LOCALCINEMA_SUPERVISOR=1）。重複開啟時新的 supervisor 只送出 show 事件後結束。

子程序結束代碼 0（使用者結束、或已有實例）與 3（元件缺失）不重啟；其他代碼或心跳逾時（DATA/supervisor/heartbeat.json，pump 每 5 秒寫一次，180 秒未更新且 state=running 才判定；電腦睡眠喚醒後重新計時；結束程式時寫 exiting）會重啟，間隔 2／5／10／30／60 秒，運行滿 120 秒重置，10 分鐘內 6 次改 300 秒冷卻。重啟以 `--recovered` 啟動，主程式讀 DATA/supervisor/session.json（service_running、window_visible）恢復服務與視窗；一般啟動會先重設 session。`--autostart` 直接啟動服務並縮至系統列。

異常寫入 DATA/logs/crash.log（1 MB 輪替為 crash.1.log）；faulthandler 寫 DATA/logs/fault.log，子程序異常結束後由 supervisor 附加到 crash.log。Tk callback 與背景執行緒例外只記錄、不重啟。後台「服務與轉檔」顯示 supervisor 的 state.json 摘要。

## 作品群組（v2.0.0）

群組帶 kind：預設 media，作品群組為 web。web 群組不接受根目錄；v2.3.0 起後台片源分頁同時列出 web 群組（網址／標題欄位、作品專用按鈕），右鍵移動清單只列 media 群組。群組管理視窗合併兩種類型，以「新增網路作品」建立 web 群組。作品以 `w`＋20 位十六進位 ID 存在 SQLite web_works，Library.refresh_web 將作品合併進 items（kind=web、episodes 空陣列、url、frame、snapshotAt），所以篩選、收藏、標籤、推薦與隱藏頻道過濾沿用既有路徑；掃描影片時保留作品項目。

前端 openPlayer 遇到 kind=web 改開作品檢視器；卡片不安裝 hover 預覽；Short 以快照當 poster，不載入任何內容。iframe 只在檢視器開啟且未凍結時存在，關閉、凍結、切換或 Hide 立即移除。

## Short 維護重點

只保留有限掛載卡片並釋放離開的播放器。新增三個項目後可移除上方舊卡片；必須以目前卡片的 getBoundingClientRect 差值補償，而非假設瀏覽器未做捲動錨定。變更 DOM 時暫停 snap，下一幀恢復。導覽必須在可能清理卡片後重新找 activeCard 的索引。

## 已知限制

沒有獨立使用者帳號或多使用者資料隔離；收藏與觀看記錄仍以影片識別共用。群組標籤是例外，已獨立儲存。非原生瀏覽器格式須轉檔，損壞／受保護／缺編碼器的影片不保證可播。前端仍是單一較大的內嵌檔案，重構需保持資源路徑與封裝一致。

服務停止採獨立 processing_paused／processing_stop 狀態，不關閉 Library；中止 FFmpeg（包含長度探測）、等待單筆暫存清理後才回報停止。轉檔 worker 保留可供重啟，待轉項目移除後可重新排程。auto_promoter 的 paused 與 enabled 分離，保留勾選偏好且阻止後續回收。停止操作於背景執行，UI 不以執行緒直接修改控制項。
