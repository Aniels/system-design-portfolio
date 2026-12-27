# 兩個可獨立執行的服務

[作品集首頁](../README.md) · [服務程式](server.mjs) · [交易實作](store.mjs) · [整合測試](service.test.mjs) · [部署與復原](OPERATIONS.md)

給一個組織的小型工具，兩個服務各自執行、各自持有資料庫與金鑰。只有公開短碼能經反向代理進入。管理頁面與 API 在主機本機使用，遠端操作走 SSH 通道。會員為內部會員名冊，沒有密碼登入、信箱驗證或公開註冊。庫存確認代表本地出庫紀錄，沒有向物流商下單。

## 在本機操作

使用 Linux 或 macOS、Node.js 24（本機驗收版本 24.24.0）及 POSIX shell。從 repository 根目錄執行，無須 npm install 或雲端帳號。

```sh
cd services
node --test
sh demo.sh
```

保留該終端機。依畫面提示在私人終端機讀取各自的暫時金鑰，貼入對應管理頁。金鑰僅在網頁記憶體使用。停止示範會移除本次的資料和金鑰。正式部署使用持久化路徑。

### 短網址

1. 開啟 http://127.0.0.1:8311 ，以 https://example.org/docs 建立連結。按「重送同一請求」，核對兩次短碼相同。
2. 示範網域 go.example.org 是佔位名稱。將回應的 code 帶入下列指令，在本機看 302 和 Location。管理頁選撤銷後重試，預期 410。
3. 正式站只接受設定清單內的 HTTPS 主機，清單內的網站也要檢查是否存在可任意跳轉的路徑。URL 會保存在資料庫中，請勿放入密碼、權杖或私人連結。

```sh
curl -i http://127.0.0.1:8311/r/CODE
```

### 會員與庫存

1. 開啟 http://127.0.0.1:8312 ，註冊 demo@example.org，再建立批次 A、100 箱。頁面在切換操作時會帶入最近的會員與批次。
2. 預留 80 箱，重送同一請求，再查可用量，應剩 20。新增 60 箱預留應收到 409。
3. 釋放第一筆預留，餘量恢復為 100。若改成確認出庫，餘量維持 20，後續釋放會被拒絕。
4. 選「讀取事件」，從序號 0 查看成功異動。多程序競爭、故障注入及重啟情境由 node --test 重現。

## API 契約

管理請求使用 `Authorization: Bearer <service-key>`。POST 使用 JSON 物件、Content-Length、上限 4096 bytes，另帶 `Idempotency-Key`（8–96 個英數、底線或連字號）。每個業務操作產生新 UUID，逾時以原 key 和同一內容重試。只記錄成功結果，失敗重送會重新判斷。重播回傳初次快照，現況請另查。

| 方法與路徑 | 輸入或行為 |
|---|---|
| POST /v1/links | `{"url":"https://example.org/docs","ttl":3600}`，ttl 為 1–31536000 秒，預設一天 |
| POST /v1/links/{code}/revoke | `{}`，永久撤銷 |
| GET 或 HEAD /r/{code} | 公開 302，未知 404，到期或停用 410，不快取 |
| POST /v1/members | `{"email":"demo@example.org"}`，限 ASCII 子集，整串小寫後唯一 |
| POST /v1/lots | `{"lot":"A","qty":100}`，每批一次，整數 1–10⁹ |
| POST /v1/holds | `{"member":"會員ID","lot":"A","qty":80}` |
| POST /v1/holds/{id}/confirm 或 /release | `{}`，只能由 held 轉入其中一個終態，無自動到期 |
| GET /v1/lots/{lot} 或 /v1/holds/{id} | 可用量或預留狀態 |
| GET /v1/events/{cursor} | 回傳 seq 大於游標的前 100 筆，接收端以租戶與 seq 去重，處理後才記下游標 |
| GET /live 或 /ready | 僅本機，分別代表程序存活、可讀取資料庫版本 |

成功 200，401 需更換認證，409 表示資料或交易衝突，413/415/422 請修正輸入。429/503 以退避及同一 key 有限重試。500 或回應遺失先保留原 key，核對紀錄後再處理。人工操作遇到逾時應留在原頁按重送，勿換 key 重建訂單。

## 這個部署做了哪些取捨

公開轉址讀取本機 SQLite，短碼為 12 個隨機 bytes 的 Base64URL 表示，資料庫主鍵防止覆寫。庫存以條件式 UPDATE 扣減，預留、事件和重播結果共用一次 BEGIN IMMEDIATE 交易。只要事件無法寫入就回滾。事件讀取不保證外部副作用只發生一次。

以單機故障域換取簡單的交易與復原流程。每個服務只部署一個寫入程序，使用本機持久磁碟。同步 SQLite 在鎖等待時可能阻塞 Node 事件迴圈。不要將 WAL 資料庫掛到網路共享磁碟。需要多機容錯、多角色權限或大量寫入時，先重新設計資料層、身分驗證與切換流程，再以目標引擎重跑不變量測試。

[全球短網址設計](../case-studies/01-url-shortener/README.md)與 [Azure SQL PoC](../case-studies/01-url-shortener/poc/README.md)是獨立版本。這裡沒有移轉舊短碼或部署全球快取，既有 Azure 延遲數據不能套用到本版本。
