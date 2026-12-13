# URL 去重與資料庫選型：SQL-first，容量待驗證

## 決策摘要

**【目前偏好，尚待 benchmark】** Metadata 優先採用 SQL single-primary + regional read replicas。以同一資料庫內的唯一約束與 transaction，原子提交 URL mapping 和冪等回應，降低部分成功、補償與復原流程的複雜度。Azure SQL Database 是候選，不代表已選定 SKU，也不代表單一 database 已能承載五年資料量。

這不是「SQL 有 ACID、NoSQL 沒有」，也不是「NoSQL 必須開全球 Strong consistency 才能去重」。真正比較的是：

- 唯一約束的作用範圍是否涵蓋業務 key。
- 多筆資料是否落在同一 transaction boundary。
- 正常運作、併發、提交結果不明及 failover 時，能保證哪些不變量。
- 滿足相同 latency、visibility、RPO/RTO 與容量要求的總成本。

本文件取代原先 NoSQL/Session 優先的 metadata baseline。[SQL-first 參考架構](README.md#6-high-level-architecture)是主方案；[Azure 入口容量與費用](azure-capacity-cost.md)的配額情境兩者適用，但原 Cosmos SKU、RU 與費用不能當成 SQL 方案報價。

## 1. 先定義「重複」

| 類型 | 本次政策 | 保證機制 |
|---|---|---|
| 同一 code 對應不同目的地 | 禁止；mapping 預設 immutable | `UrlMapping.shortCode` primary key，衝突不可 overwrite |
| 同一請求被重送 | 冪等保存期限內回原結果 | `UNIQUE(ownerId, idempotencyKey)` + 同一 transaction 保存 mapping、requestHash、原始回應 |
| 不同請求縮短同一 URL | 預設允許 | 不建立全站 URL 唯一約束；owner、活動、到期時間與統計可能不同 |

若產品要「同 owner、相同 URL 與選項重用短鏈」，另行定義 owner-scoped content dedup；不把這項需求偷偷併入 idempotency。相同 body、不同 Idempotency-Key 預設是不同請求。

## 2. 原子性、隔離與跨區一致性不是同一件事

| 能力 | 解決什麼 | 不保證什麼 |
|---|---|---|
| Atomic transaction | mapping 和冪等結果全部提交或全部 rollback | 不自動識別哪些請求應視為重複 |
| Primary key / unique constraint | 在約束範圍內拒絕重複 key，包含併發 insert | 不會自行推導「兩個不同字串其實是同一 URL」 |
| Isolation / concurrency control | 規範併發 transaction 的互動；保護讀後寫規則 | 一般 `SELECT` 查不到後再 `INSERT` 並不因此安全 |
| Global read consistency | 另一區、另一個 client 何時能看到已確認寫入 | 單靠 Strong read 不能讓兩筆獨立寫入變成一筆原子交易 |
| Replication durability / RPO | 區域故障後是否仍保留已確認交易 | 本地 ACID 不代表非同步 geo replica 零資料遺失 |

SQL 的優勢是把本案相關資料放入同一 database 後，可直接使用跨表交易與 unique constraints。不能只包 `BEGIN/COMMIT` 卻沒有唯一約束，也不必為這些 insert-only 不變量一律開最高 isolation level。若增加其他讀後寫規則，需另檢查 locking/isolation。

Cosmos DB for NoSQL 在同一 container、同一 logical partition 內也支援 ACID transactional batch；single-write authority 下，使用相同 partition key 與 id 的 create 可拒絕重複，不必為此把全域讀取一致性改成 Strong。其 unique key policy 也是 logical-partition scoped，不是跨 partition 全域索引。

本案原模型按 `shortCode` 分區，而冪等紀錄按 owner/key 定位，兩者通常無法同批提交。**即使開 Strong，也不會擴大 transactional batch 的邊界。** 改用 owner 分區則需重新處理 code lookup、巨大 owner、hot partition 與跨 owner 唯一性，並非免費解法。

## 3. SQL create path

### 概念資料模型

以下是約束設計，不是可直接執行的 DDL；欄位大小、索引與 SQL dialect 待實測決定。

```text
UrlMapping
  shortCode PRIMARY KEY
  ownerId, destinationUrl, createdAt, expiresAt, status, version
  publicHost（若採多 hostname 入口）

CreateRequest
  ownerId, idempotencyKey, requestHash, shortCode
  responseStatus, responseBody, retainedUntil
  UNIQUE(ownerId, idempotencyKey)
  FOREIGN KEY(shortCode) -> UrlMapping(shortCode)
```

`shortCode` 和 Idempotency-Key 使用明確的大小寫敏感／binary equality 語意；不能讓 SQL 預設的 case-insensitive collation 把不同 Base62 code 視為相同。Key 的長度與允許字元也需明訂。requestHash 包含 owner 範圍內的完整有效請求內容與選項，使用版本化、可重現的序列化規則。

### 提交與重試

```text
驗證請求、權限、URL/expiration、Idempotency-Key
-> 在 primary 查既有 CreateRequest（只是快路徑，不是併發保證）
   -> 存在：比對 requestHash；相同回原回應，不同回 409
   -> 不存在：產生 code、準備原始回應
      -> BEGIN TRANSACTION
         -> INSERT UrlMapping
         -> INSERT CreateRequest（含原始回應）
         -> COMMIT
      -> commit 確認後才發布 cache、回 201
```

- 同 key 的兩個請求都可能通過前置查詢，但只有一個能提交 unique key；失敗者 rollback 整筆 transaction，包括自己剛插入的 mapping，再向 primary 讀取勝出結果並比對 requestHash。
- 依實際違反的 constraint 分流：冪等 key 衝突應回讀結果；shortCode 衝突才有限次重新發號。不可把任意 DB error 都當 collision。
- Deadlock、暫時性故障與 ambiguous commit 使用有 budget 的重試；每次沿用原 Idempotency-Key。提交結果不明時，先向 authority 解析結果；無法確認則回明確可重試錯誤，不能宣稱未提交或換 key。
- transaction 內不呼叫外部 reputation service、Redis 或 event bus，避免長交易與持鎖。Cache 寫入失敗不 rollback 已提交資料，也不能把它回報成「建立未成功」。
- 因兩張表一起提交，不需要持久化 `pending` 冪等紀錄來跨步驟協調。回應遺失仍可從已提交的 CreateRequest 找回原結果。
- 冪等紀錄到期後不再承諾同 key 回原結果；`retainedUntil` 的期限仍為 **【TBD】**。不得在仍有有效冪等引用時硬刪 mapping，過期／停用狀態也不能靠重試重新啟用。

ID 可能因 transaction rollback 而留下空號，這是可接受的，不要求連號。Snowflake-like ID 仍是發號方案；SQL transaction 不等於必須使用集中式 auto-increment。

### 若需求改成「相同長網址也不能重複建立」

上面的 request unique key **不會**阻止兩個不同 key 建立同一長網址。若產品確認要內容去重，可增加 `UrlDedup`，用 `(ownerId, policyVersion, contentFingerprint)` 作唯一鍵，指向 mapping；fingerprint 涵蓋保守正規化後的 URL 與影響重用的選項。

SQL 的價值是 `UrlDedup`、mapping、CreateRequest 可同庫提交。併發搶同一內容時，落敗者 rollback 候選 mapping，回讀並確認勝出資料的完整內容／狀態，再在 transaction 中把自己的冪等結果連到勝出 mapping；仍須處理同時發生的停用／過期。不是只加一個 `UNIQUE(destinationUrl)` 就完成。

長 URL 也需考慮 SQL index key 長度限制，不能無條件把全文放進 unique index。使用 hash 必須保留原始比對資料；hash 相同但內容不同時，不得誤合併，需明確碰撞處理或回傳可診斷錯誤。expired/disabled mapping 是否重用、建立新版本或拒絕，需先定義，不能由 unique constraint 自行決定。此為選配設計，**目前不啟用**。

## 4. SQL 與 NoSQL 的實際取捨

| 面向 | SQL-first candidate | Cosmos DB for NoSQL candidate |
|---|---|---|
| mapping + 冪等結果 | 同 database transaction + unique constraints，復原路徑較短 | 同 partition 可 batch；原先不同 partition 模型需改 key 或增加可恢復 workflow |
| 單 code 唯一性 | Primary key；約束範圍內由 DB 裁決 | 固定 routing、single-write authority 下的 conditional create |
| Regional reads | Geo read replica 可能落後；miss 有限度 fallback primary | Session/Eventual replica 可能落後；miss 有限度 fallback authority |
| 水平擴展 | 跨 database sharding 後，原先跨表交易與唯一約束不再自動全域成立 | Partitioning 原生，但 transaction/unique key 仍有 partition boundary |
| 運維成本 | 索引、交易 log、鎖競爭、備份、geo redo、shard routing | RU、索引、logical/physical partition、跨 partition workflow 與修復 |
| 故障切換 | Async geo replication 可能遺失已確認交易 | 保證取決於 consistency、replication 與 failover 設定 |

兩者在 single-write + asynchronous regional reads 下，確實都有 authority、複寫延遲與 stale-read 問題；但多筆交易範圍、索引模型、容量與操作負擔不一樣，不能說「完全沒區別」。

## 5. 無法靠選 SQL 消除的系統限制

### 容量與 sharding

題目是每天 1 億次 create，平均約 1,157/s；10× peak 假設約 11,574/s。五年約 1,825 億筆 mapping，不能只看寫入 QPS 就宣稱單一 SQL database 足夠。

需計入 table、所有 indexes、冪等紀錄、log、backup 與 replicas；原 Cosmos 試算的每筆含索引大小不能直接移植到 SQL。比較 Azure SQL 各 tier 或其他 SQL 引擎的實際 storage/IO/log 上限與總成本，不在未量測前指定可承載全部資料的 SKU。

**容量上界檢查：**[Azure SQL Database Hyperscale](https://learn.microsoft.com/en-us/azure/azure-sql/database/service-tier-hyperscale?view=azuresql) 的單一 database 文件上限為 128 TB。若假設每筆 mapping 加索引為 1,000 B，光這張表的五年資料就約 182.5 TB（十進位估算，非實測），已不能放進該單庫。實測若更小，仍要計入冪等、保留空間，並驗證寫入、log 與 geo-redo 吞吐。

若必須分 database：mapping 按 code 路由、冪等按 owner/key 路由可能落到不同 shard，SQL 也會遇到跨 shard transaction 問題。**待驗證候選**是用 `(ownerId, idempotencyKey)` 選固定邏輯 shard，讓 mapping 與冪等結果共置，再讓短碼帶可解出的邏輯 shard ID，供 redirect 查表。不同 shard 的 code 空間必須不重疊；搬遷只改 logical-to-physical routing，並保證同一 shard 同時只有一個寫入權威。需另外驗證編碼容量、流量偏斜、搬遷／回滾與重試，不可用「每 shard 有 unique index」代替全域保證。若無法共置，才考慮跨 shard 協調流程；目前未定案。

### 跨區故障與可用性

Azure SQL active geo-replication 是 asynchronous；primary commit 成功不代表每個 geo-secondary 已可讀，也不代表 forced failover 必然 RPO=0。若冪等紀錄與 mapping 一起遺失，使用者重試仍可能建立另一 code，本地 atomicity 無法補回遺失交易。

嚴格要求區域故障後也不遺失已確認結果，就必須採能符合要求的複寫／提交協定與 failover policy，並接受跨區 RTT 或停止建立服務的代價。這是額外需求，不能由「SQL」這個分類推出。網路分割時，嚴格全域裁決與所有區域獨立接受成功建立不能兼得。

非寫入區先讀本區 replica；僅在查無或暫時不可用時，依 timeout 與流量預算回查 primary。這不能解決 stale-positive 的停用狀態。只有 primary 確認的 `404` 才能短期負快取；回查失敗不是不存在。停用／到期仍要 cache TTL、version/tombstone、purge 與明訂 propagation SLA；要求立即停用的連結一開始就不能用正向快取回應。SQL 強一致 primary 不會讓 CDN 自動同步。

### URL 語意與 code 空間

- 不任意移除 query、排序帶簽章參數或變更 path 大小寫；正規化需定義可保持語意的規則。
- 若日後採 owner-scoped content dedup，key 須涵蓋 URL、有效選項與 policy version；hash 只是索引，仍應比對原始內容，處理 hash collision 及 expired/disabled 的生命週期。熱門 owner/key 可能造成鎖／分區競爭。
- 不重用既有 code 指向另一目的地；資料刪除後也需發號／保留策略，不能假設 unique constraint 能保護已刪除的歷史 code。
- 64-bit ID 完整 Base62 最長 11 字元。固定 8 字元不是直接截短即可；必須重算位元配置、服務壽命、worker/region/sequence 容量。
- 可逆混淆必須維持 code 空間的一對一映射；換演算法／key 時也需證明不與既有發行 code 衝突。

## 6. 驗證與決策門檻

1. 同 key/同 body 高併發只提交一份 mapping，所有成功回應相同；同 key/不同 body 回 `409` 且不殘留 loser mapping。
2. 注入 code collision、deadlock、commit 前後 crash、response lost、cache write failure；確認不覆寫、不重新建立已成功請求，並保留可診斷的錯誤與 metrics。
3. 明訂冪等保存窗口，測窗口內／清理後的行為；跨區請求不得用 stale replica 的「不存在」判定可建立。
4. 以五年資料分布／索引模型量 primary TPS、commit P99、log IO、鎖等待、replica redo/visibility lag，以及 cache miss throughput，不只測空表 insert。
5. Forced failover 分別量 mapping 與冪等結果的 observed RPO/RTO，清楚區分「正常重試不重複」和「區域資料遺失後仍不重複」。
6. SQL 與 Cosmos 以相同去重政策、冪等窗口、replica 數、資料量、cache hit、visibility 與 RPO/RTO 比 equal-SLO cost；Cosmos 跨 partition 復原和 SQL sharding 成本都要算入。

**改變 SQL-first 偏好的條件：** SQL 無法在合理成本下達容量／log／replica SLO，或實測證明 NoSQL 能以可接受的 partition 模型、較低復原複雜度達到相同 correctness contract。若需求改為各區獨立寫入或嚴格全球立即可讀，重新選 replication/coordination model，而不是只替換資料庫品牌。

## Sources

- [SQL UNIQUE constraints](https://learn.microsoft.com/en-us/sql/relational-databases/tables/unique-constraints-and-check-constraints?view=sql-server-ver17)：重複值由 DB 拒絕；Azure SQL Database 亦適用。
- [Cosmos DB transactional batch](https://learn.microsoft.com/en-us/azure/cosmos-db/transactional-batch)：同 container、同 logical partition 的 ACID transaction。
- [Cosmos DB unique keys](https://learn.microsoft.com/en-us/azure/cosmos-db/unique-keys)：唯一性限 logical partition，不是跨 partition 全域約束。
- [Azure SQL active geo-replication](https://learn.microsoft.com/en-us/azure/azure-sql/database/active-geo-replication-overview?view=azuresql)：非同步 transaction-log replication；secondary transactionally consistent 不等於已追上 primary。
