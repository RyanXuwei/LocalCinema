# 安全邊界

LocalCinema 是可信任本機／區網的私人影音工具，並非面向公網的多租戶服務。

## LAN admission

後台產生帶存取碼的 LAN 入口連結（`http://IP:連接埠/存取碼/`，舊的 `?access=` 仍可用），首次成功後轉成 HttpOnly／SameSite=Lax Cookie（支援掃碼後頂層導覽）；沒有有效 Cookie 的 loopback 仍以擁有者身分進入。

v2.9.0 起另有訪客存取碼（app_settings.guest_access_key，與 lan_access_key 不同，可在後台重新產生）。訪客 Cookie 也存在 cinema_access，Handler.role='guest'。do_POST 依 guest_post_policy 白名單：群組解鎖／分頁心跳／上鎖、prepare、recommend、works/check（只回結果不寫庫）、keyframes action=list 允許；watch／exposure／works/visit 回 200 但不寫入；其他全部 403。前端以 html.guest-mode 隱藏編輯控件只是體驗，授權以後端為準。loopback 帶訪客 Cookie 時同樣是訪客。媒體仍以串流提供，無法阻止技術上擷取已傳送的影片內容；UI 只移除下載入口。Host／Origin 檢查、前端請求 token 與防嵌入標頭提供額外限制。CORS 或 UI 隱藏本身不等於授權。

不要把入口連結、cookie、設定或資料庫提交 Git／貼到公開問題；也不要自行開放路由器連接埠。HTTP 不加密傳輸，請用可信任網路；密碼 hash 不會令 HTTP 密碼傳輸變成加密。

## 分享頁（v2.12.0）

/share/<144-bit 隨機代碼>/ 本身即授權，由路徑決定，不讀寫任何 cookie；Handler.share 存在時 role 固定為 guest，沿用 guest_post_policy，/api/shares 只有擁有者可用。locked 模式的清單、封面、媒體、相容檔、推薦與 POST 的 id／episode 都經 SharePages.may_read／items 過濾，且不回傳篩選條件、收藏與觀看資料。頁面與 JS／CSS 的根路徑於送出時改寫到 /share/<代碼>/ 之下，代理端可只開放此路徑。Host／Origin 檢查照舊。

v2.12.1 起，loopback 請求若帶有 PROXY_HEADERS 任一標頭，視為經代理的外部請求，必須有有效存取碼 Cookie。代理若不送這些標頭，或自行注入 cinema_access，外部訪客仍會成為擁有者，部署時須以無 Cookie 的請求確認首頁回 403。

## 隱藏頻道

PBKDF2-HMAC-SHA256（每密碼隨機 salt、200000 iterations）保存驗證值，設定可改密碼但不可回讀。正確密碼解鎖相符頻道，伺服器以不透明 cookie token 保存 session，授權含 group revision，最多 8 小時。每來源位址一分鐘最多 5 次失敗。

隱藏頻道過濾群組、items、groupCategories／groupTags 與代表圖；媒體、封面、preview prepare、推薦與影片操作也受後端檢查。更改隱藏設定或密碼撤銷既有 revision。後台重啟不延續 session。

相同影片若也屬公開群組可由公開群組存取；此功能不隔離硬碟檔案、不防電腦本機使用者，亦不能撤回已下載內容。既有 LAN 存取碼與頻道密碼是不同控制。

## 隱蔽與 Hide

毛玻璃只改畫面；Hide 會暫停／禁音／隱藏內容。兩者不是加密或權限措施。系統播放器不使用網頁遮罩，因此開啟人工檢查成品時會另行提醒。

## 作品群組

作品網址只接受 http／https，拒絕含帳號密碼的網址。新增或重新擷取時，主機會以 urllib 讀取標頭與標題，並以暫時設定檔的 Edge／Chrome 無頭模式開啟網站；這代表任何已取得 LAN 授權的裝置都能讓主機連線到它指定的網址（含區網位址），請只在可信任網路使用。快照瀏覽器使用無痕、暫存 profile，不讀取使用者的瀏覽器登入資料。

前端 iframe 使用 sandbox（允許 scripts、same-origin、forms、popups、modals），不允許 top-navigation，referrer 為 no-referrer。作品網站與映室不同來源，不能讀取映室 API 或 cookie。新增、編輯、刪除與重新擷取都需 X-Cinema-Token，並經群組可見範圍檢查；刪除 API 需要再次帶入作品 ID 作為確認。重新擷取可上傳瀏覽器分頁擷取的圖片（僅 /api/works/snapshot-upload 放寬至 16 MiB），後端以 Pillow 驗證 JPEG／PNG／WEBP 與尺寸後重新編碼保存；分頁擷取需要使用者在瀏覽器的分享提示中同意，且只在安全來源（localhost）可用。

## 作品備註

備註可能含帳號、密碼或內部路徑。它以明碼存在 SQLite，並隨片庫 API 傳給所有可見該群組的瀏覽器；HTTP 傳輸不加密。敏感備註應放在隱藏頻道，且僅在可信任網路使用。備註中的連結以 rel="noopener noreferrer" 開新分頁。

## 資料備份

備份含 config.json 中的密碼雜湊、群組與作品備註（可能含帳號密碼），請把備份資料夾視同個人資料保存，不要上傳公開位置。還原只接受符合命名規則、位於備份資料夾內的檔名，需要再次輸入完整檔名，並先建立還原前安全備份。還原會撤銷所有隱藏頻道授權。

## 問題回報

請提供版本、重現步驟、合成片單及錯誤摘要。移除影片名稱、路徑、存取連結、密碼與設定資料。尚未設定專用漏洞回報管道，請勿在公開 issue 張貼敏感細節。

## 快取清理

清理僅針對已驗證存在另一份完整保存副本的程式快取，逐檔核對 SHA256 並排除待辦引用，不依檔名或年齡直接刪除影片。空間不足會停止轉檔，不自動刪除原始影片或清空回收筒。搬移路徑、快取統計與清理入口僅在本機後台提供，不透過媒體 API 暴露。

## 最後分頁關閉上鎖

lock_on_page_close 預設關閉。開啟會撤銷既有群組授權，重新解鎖後綁定同一瀏覽器的分頁登記。分頁識別 cookie 不是授權，不能用它存取隱藏媒體。關閉最後一頁移除伺服器授權，清單與媒體讀取均由後端拒絕。分頁心跳15秒，90秒無心跳則在存取檢查失效；不能保證強制終止瞬間通知送達。瀏覽器背景節流可能使仍開啟的頁面逾時，採保守鎖定。舊的或已緩存、已下載內容不會因此從客戶端抹除。LAN access 不受此選項撤銷。
