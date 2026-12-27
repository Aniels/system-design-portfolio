# Design a Global URL Shortener

[執行單機短網址服務](../../services/README.md#短網址) · [部署與回滾](../../services/OPERATIONS.md)。這是獨立的 SQLite 版本，以下 Azure PoC 的測量結果僅適用於原實驗。

**面試入口：[3 分鐘互動 Azure 架構圖](presentation.html)** · 下載單一 HTML 即可離線開啟；按主題切換重點，或看下方的 [3 分鐘講解順序](#15-interview-summary)。

- [資料庫選型](database-selection.md)：目前先驗證 SQL single-primary + geo read replicas；同庫交易原子提交 mapping 和冪等回應。
- [Azure 入口容量與成本](azure-capacity-cost.md)：入口配額與命中率敏感度可用來檢驗兩個候選架構；其中 Cosmos 的規格與月費是舊候選試算，不是 SQL 方案的容量證明或報價。
- [單區 Azure PoC](poc/README.md)：用 Container Apps Consumption 和 Azure SQL 示範建立、轉址、到期與重試，不部署全球藍圖上的快取或複寫服務。

## Status

**SQL-first reference design; production validation pending**

已完成架構與容量情境試算。Azure SQL SKU／是否需要分片、入口拓撲、跨區可見性、故障切換與全站成本均尚未定案；未宣稱已部署或達成題目 SLO。

> 標記：
>
> - **【已確認事實】**：題目明確提供，或可由提供數字直接計算。
> - **【設計假設】**：為完成設計而採用，但仍需產品或實測確認。
> - **【已採用決策】**：本次設計選擇。
> - **【推論】**：由 workload 與架構限制推導。
> - **【TBD】**：目前證據不足，需 issue 或 benchmark 補完。

## 1. Problem Statement

### 系統目標

設計一個全球短網址服務，提供：

- 長網址轉換為唯一短網址。
- 以短網址進行低延遲 HTTP redirect。
- 支援 expiration time。
- 提供基本點擊統計，包括點擊數、國家與時間維度。
- 確保同一 `shortCode` 不會對應到兩個不同 URL。

### 使用者與主要使用情境

1. 已驗證使用者或 API client 建立短網址。
2. 全球匿名使用者點擊短網址並被導向原始 URL。
3. 短網址擁有者查詢聚合後的基本統計。
4. 系統管理員停用惡意、過期或違規短網址。

### 系統邊界

系統負責 `shortCode` 產生與唯一性、URL metadata、redirect serving、cache hierarchy、點擊事件擷取與聚合、multi-region routing/replication/failover，以及 abuse prevention。

### Out of scope

- 自訂網域與完整 DNS hosting。
- 進階 BI、漏斗與歸因分析。
- 惡意網站內容掃描引擎的完整實作。
- 廣告投放與 monetization。
- 可編輯 destination URL 的完整產品語意；本設計預設 mapping 盡量 immutable。

## 2. Requirements

### Functional requirements

1. `POST /v1/urls` 建立短網址。
2. `GET /{shortCode}` 回傳 `302` 或 `307` redirect。
3. 建立時可指定 `expiresAt`。
4. `GET /v1/urls/{shortCode}/stats` 查詢聚合統計。
5. `shortCode` 全域唯一。
6. 過期、已確認停用或不存在的 short code 不得導向目的地。快取端的停用收斂目標待定；若要求立即停用，該連結不得以正向快取回應。
7. 建立 API 支援 idempotency，避免 retry 產生多筆 URL。
8. 點擊統計失敗不得拖垮 redirect hot path。

### Non-functional requirements

| 目標 | 狀態 | 說明 |
|---|---|---|
| Redirect P99 latency | **【已確認事實】< 50 ms** | 題目提供；應以 end-to-end 測試驗證 |
| Redirect availability | **【已確認事實】99.99%** | 題目提供 |
| URL retention | **【已確認事實】至少 5 年** | 題目提供 |
| Redirect throughput | **【已確認事實】100 億次/day** | 平均約 115,741 RPS |
| Create throughput | **【已確認事實】1 億次/day** | 平均約 1,157 writes/s |
| Peak factor | **【設計假設】10× average** | 尚未由流量資料確認 |
| Durability | **【TBD】** | 需定義 metadata 與 analytics 的 RPO/RTO |
| Global visibility after create | **【TBD】** | 先確認產品可接受的延遲，再量測副本可見性及使用回查的使用者路徑 |
| Destination mutability | **【設計假設】預設 immutable** | 降低 stale-positive 與 cache invalidation 風險 |
| Analytics coverage / freshness | **【TBD】** | MVP 只計回源成功轉址；全球版要定義 Edge 命中的涵蓋率、容忍遺失及更新延遲 |

### Consistency requirement

- `shortCode` 唯一性：authoritative write operation 內由唯一約束／conditional create 原子裁決，不等於所有 regional reads 必須全球 Strong。
- 同一 create request 的重試：必須 idempotent。
- Redirect metadata：SQL geo-replica 非同步讀取，需另訂 global visibility SLA；Cosmos Session 是比較候選。
- Analytics：允許 eventual consistency。可對已收到、可能重送的事件去重；無法藉此找回從未收進管線的事件。

## 3. Scale Estimation

### Request rate

**【已確認事實】**

```text
Create average QPS = 100,000,000 / 86,400 ≈ 1,157
Redirect average QPS = 10,000,000,000 / 86,400 ≈ 115,741
```

**【設計假設】10× peak factor：**

```text
Create peak QPS ≈ 11,574
Redirect peak QPS ≈ 1,157,407
```

Peak factor 尚未由真實流量驗證；正式容量規劃需以 traffic trace 或業務活動模型替換。
若兩類尖峰同時發生，入口需承接約 **116.9 萬 RPS**；Edge 命中只減少回源，不降低入口請求數。見 [入口容量與故障邊界](#79-global-ingress)。

### URL count

```text
100,000,000/day × 365 × 5 = 182,500,000,000
```

依每日建立量及五年保留期估算，五年累積約 **1,825 億筆 URL mapping**；這不是單一 database 已能承載的容量。

### Storage

單筆 URL metadata 大小未在討論中確認，因此不提供虛假總容量。

```text
Metadata storage
= 182.5B × average serialized item size × replication factor
```

待量測：`shortCode`、`destinationUrl`、`ownerId`、timestamps、status、version、policy flags、DB/index overhead。

### Bandwidth

Redirect response bytes、URL 長度分布與 TLS/header overhead 未確認。

```text
Egress = redirect RPS × average response bytes
Analytics ingress = event rate × average event size
```

若每次成功 redirect 都產生一筆事件，平均約 115,741 events/s；回源事件只覆蓋未由 Edge 直接回應的流量。若改收全量 Edge access logs，還要計入 create、失敗請求等篩選前的匯出量。Event 大小、batch 與 retention 皆為 **【TBD】**。

### Cache capacity

不以 1,825 億總資料量計算 cache，而以 active working set 計算：

```text
Cache memory
= working-set entries × memory per entry × replication/headroom
```

已採用多層 cache：

1. Edge cache：hottest URLs。
2. Process-local cache：instance hot set。
3. Regional distributed cache：regional warm set。
4. Database：完整 source of truth。

Cache hit ratio、working-set size、entry overhead 與 regional locality 必須由 trace-driven benchmark 驗證。

### Queue capacity

10× peak 且每次 redirect 產生一筆事件的情境，約 1,157,407 events/s；若按 access log 匯出整個 profile，容量須按篩選前的總請求量重算。

```text
Backlog bytes
= peak event rate × event bytes × maximum tolerated outage duration
```

Event size 與允許 outage duration 未決，因此容量為 **【TBD】**。

## 4. API Design

### Create URL

```http
POST /v1/urls
Authorization: Bearer <token>
Idempotency-Key: <client-generated-key>
Content-Type: application/json

{
  "url": "https://example.com/a/very/long/path",
  "expiresAt": "2027-01-01T00:00:00Z"
}
```

```http
HTTP/1.1 201 Created
Location: https://s.io/k3FW91Pa
Content-Type: application/json

{
  "shortCode": "k3FW91Pa",
  "shortUrl": "https://s.io/k3FW91Pa",
  "expiresAt": "2027-01-01T00:00:00Z",
  "status": "active"
}
```

Idempotency record：

```text
(ownerId, idempotencyKey) -> requestHash, shortCode, response
```

- 相同 key 與相同 body：回原結果。
- 相同 key 與不同 body：`409 IDEMPOTENCY_KEY_REUSED`。
- Idempotency retention：**【TBD】**。
- 保證限於冪等紀錄保存窗口；不同 key 的相同 URL 預設允許建立不同短鏈。
- SQL baseline 以同庫 transaction 提交 mapping、冪等紀錄與原始回應；併發衝突者 rollback 後向 primary 讀回結果，不依賴先查再寫。

### Redirect

```http
GET /k3FW91Pa
```

```http
HTTP/1.1 302 Found
Location: https://example.com/a/very/long/path
Cache-Control: public, max-age=0, s-maxage=<policy>
```

錯誤：

- `404 SHORT_CODE_NOT_FOUND`
- `410 SHORT_CODE_EXPIRED`
- `410 SHORT_CODE_DISABLED`
- `429 RATE_LIMITED`
- `503 REDIRECT_DEPENDENCY_UNAVAILABLE`

**【已採用決策】** 預設使用 `302` 或 `307`，不以 `301` 長期保存 redirect。上方 `Cache-Control` 僅適用可快取的路徑；其他回應使用 `no-store`。`302`／`307` 可否在特定 Edge 配置下命中，須與到期、停用與 origin outage 情境一起驗證。

### Stats

```http
GET /v1/urls/{shortCode}/stats?from=...&to=...&granularity=hour&cursor=...
Authorization: Bearer <token>
```

```json
{
  "shortCode": "k3FW91Pa",
  "totalClicks": 123456,
  "byCountry": [{"country": "TW", "clicks": 45678}],
  "timeSeries": [{"bucketStart": "2026-07-29T10:00:00Z", "clicks": 1234}],
  "nextCursor": null,
  "dataFreshnessAt": "2026-07-29T10:05:00Z"
}
```

### API policy

- Versioning：URI major version `/v1`。
- Create/stats 需要 OAuth/OIDC token 或 API key；redirect anonymous。
- Owner 或具 RBAC 權限的管理員才能看 stats/停用 URL。
- Edge/WAF 做 source-IP abuse protection；API layer 依 tenant/user/API key quota。
- 只對 idempotent read 或帶 idempotency key 的 create 重試，採 exponential backoff with jitter。

## 5. Data Model

### URL metadata

```json
{
  "id": "k3FW91Pa",
  "shortCode": "k3FW91Pa",
  "destinationUrl": "https://example.com/a/very/long/path",
  "ownerId": "usr_123",
  "createdAt": "2026-07-29T10:00:00Z",
  "expiresAt": "2027-01-01T00:00:00Z",
  "status": "active",
  "version": 1,
  "createdRegion": "japaneast"
}
```

- SQL baseline：`shortCode` primary key；以明確大小寫敏感／binary equality 保留 Base62 語意。索引與單庫容量待驗證，尚未宣稱 sharding 設計完成。
- NoSQL 對照方案 partition key：`shortCode` / `/id`。
- 主要查詢：point lookup by `shortCode`。
- Owner listing 需額外 owner-index/container 或獨立 lookup model：**【TBD】**。
- 唯一性：SQL primary key；NoSQL 對照採 authoritative conditional create，不允許 overwrite。
- Mapping 預設 immutable；狀態可由 `active -> disabled/expired`。
- 清理資料不能代替在 redirect path 檢查 `expiresAt`；SQL 清理／歸檔不得違反五年保留期或刪除仍被冪等紀錄引用的 mapping。
- URL metadata 至少保留 5 年；analytics retention/privacy policy 為 **【TBD】**。

### Idempotency record

SQL baseline 對 `(ownerId, idempotencyKey)` 建立 unique constraint，`shortCode` 引用 mapping；兩者同庫、同 transaction 提交。以下是邏輯資料形狀，不限定 SQL 儲存為 JSON。`retainedUntil` 是冪等紀錄保存期限，不是 URL 到期時間。

```json
{
  "ownerId": "usr_123",
  "idempotencyKey": "<client-generated-key>",
  "requestHash": "...",
  "shortCode": "k3FW91Pa",
  "responseStatus": 201,
  "responseBody": {"shortCode": "k3FW91Pa", "shortUrl": "https://s.io/k3FW91Pa", "expiresAt": "2027-01-01T00:00:00Z", "status": "active"},
  "createdAt": "...",
  "retainedUntil": "..."
}
```

### Click event

```json
{
  "eventId": "globally-unique-event-id",
  "shortCode": "k3FW91Pa",
  "occurredAt": "2026-07-29T10:01:02.123Z",
  "receivedAt": "2026-07-29T10:01:02.140Z",
  "country": "TW",
  "edgePop": "TPE",
  "region": "japaneast",
  "userAgentClass": "mobile",
  "schemaVersion": 1
}
```

Aggregate key：`(shortCode, timeBucket, country) -> clickCount`。

## 6. High-Level Architecture

Azure 參考拓撲：Region A/B 示意正常路由與單一寫入權威，不代表最終區域數、SKU 或 Front Door profile 數。

```mermaid
flowchart TB
    Client[Global Client] --> Edge[Azure Front Door Premium / WAF]
    Edge -->|eligible cache hit| Hit[302 / 307]
    Edge -->|GET miss or bypass| Redirect[Redirect Service / Container Apps / L1]
    Edge -->|POST no cache| Create[Create Service / Container Apps]
    Edge -->|authorized GET no cache| Stats[Stats API]

    Redirect -->|L1 miss| Redis[(Azure Managed Redis / per region)]
    Redirect -->|L2 miss in Region A| Primary[(Azure SQL primary / Region A)]
    Redirect -->|L2 miss in Region B| Replica[(Azure SQL geo-secondary / Region B)]
    Redirect -. bounded fallback on replica miss or transient failure .-> Primary
    Create --- IdGen[Snowflake-like ID / Base62]
    Create -->|one transaction: mapping and idempotency result| Primary
    Primary -. async geo-replication .-> Replica

    Edge -. access logs for global candidate .-> Queue[Azure Event Hubs]
    Queue --> Worker[Async Analytics Worker]
    Worker --> Aggregate[(Analytics Aggregate Store)]
    Worker --> Archive[(Azure Blob Storage)]
    Stats --> Aggregate
```

### 元件責任

- **Front Door／WAF**：L7 路由、探測健康 origin、rate limit；只有可快取 redirect 路徑會使用 Edge cache，create/stats 不快取。
- **Redirect Service**：讀 metadata、檢查 status/expiration、回 redirect。
- **Create Service**：驗證 URL、idempotency、產生 code，以同庫 SQL transaction 與唯一約束提交 mapping／冪等結果。
- **Local/Regional cache**：hot/warm working set；不是 source of truth。
- **Azure SQL（候選）**：primary 裁決寫入；其他區域由 read-only geo-secondary 就近讀取。兩個角色不代表固定同一個 SKU 或分片方案。
- **Event Hubs／聚合 worker**：非同步管線；圖中是能涵蓋 Edge hit 的全球版候選，不等於無損。MVP 可只收 origin events。
- **Observability**：SLI、trace、capacity、lag、failover 與 security audit。

## 7. Detailed Design

### 7.1 Short code generation

| 方案 | 優點 | 問題 |
|---|---|---|
| Random Base62 | 簡單、不可預測 | collision probability、需 retry/lookup |
| UUID + Base62 | 唯一性高 | code 較長 |
| Auto-increment + Base62 | 短、簡單 | central bottleneck、可預測、跨 region 發號 |
| Snowflake-like ID + Base62 | 分散式唯一、高吞吐 | 時間/容量可推測、clock/worker 設計 |
| Hash(longURL) | deterministic | truncation collision、canonicalization、無法自然支援每次建立不同 URL |

**【已採用決策】**

```text
Snowflake-like 64-bit ID
-> reversible obfuscation/permutation
-> Base62
```

- 唯一性由 timestamp/region/worker/sequence 保證。
- Obfuscation 降低 enumeration 與流量推測。
- DB 唯一約束（SQL）／conditional insert（NoSQL）作最後 correctness guard；不可覆寫衝突 mapping。
- Clock rollback、worker ID lease 與 sequence overflow 必須測試。

### 7.2 Create path

```text
Client
-> Edge/Gateway
-> AuthN/AuthZ + rate limit
-> Validate URL / expiration
-> Check idempotency record at the primary
-> Generate distributed ID
-> Reversible obfuscation + Base62
-> SQL transaction: insert mapping + idempotency response
-> Commit with primary key / unique constraints
-> Best-effort cache publish / clear negative entry
-> Return 201
```

- `(ownerId, idempotencyKey)` unique constraint 與同庫 transaction 保證保存窗口內的 retry correctness；前置查詢只是快路徑。
- 相同 key 併發時，失敗者 rollback 全部 insert，再向 primary 讀回勝出結果並比對 requestHash；內容不同回 `409`。
- Commit 結果不明時沿用原 key 解析結果，不能換 key 重建。Cache 不在 transaction 內，失敗不撤銷已成功建立。
- Code conflict 時產生新 ID 並有限次 retry。
- Retry 超限回 `503`，不得無限重試。

### 7.2.1 Duplicate policy 與系統限制

- Code 唯一、請求冪等、同 URL 內容去重是不同需求；目前只強制前兩項，不採全站內容去重。
- SQL 的優勢是本案兩張表可在同一 database transaction 提交，不是 SQL 分類天然提供全球 Strong reads；NoSQL 也有 conditional create 與 partition-local ACID。
- 原 Cosmos `/id = shortCode` 模型無法直接跨 partition 原子提交 owner/key 冪等紀錄；開啟 Strong 不會補上跨 partition transaction。
- SQL 若日後跨 database sharding，同樣必須解決 mapping／冪等共置、routing 與全域唯一性，不能假設單庫約束自動延伸。
- 冪等保證受 retention 與 failover RPO 限制；64-bit ID 完整 Base62 最長 11 字元，不能直接截成 8 字元而仍宣稱唯一。

完整比較、SQL 提交流程、URL 正規化與生命週期限制見 [URL 去重與資料庫選型](database-selection.md)。

### 7.3 Redirect path

```text
Client -> Front Door
  eligible Edge hit -> return cached 302/307 within TTL
  miss / bypass -> regional Redirect Service
    -> L1 -> regional Redis -> local SQL on cache misses
    -> bounded primary lookup only on geo-secondary miss or transient failure
    -> validate status and expiresAt -> 302/307, 404, 410 or 503
```

- 服務讀到有效 mapping 時，依剩餘有效期回填 L1／Redis；過期或確認停用回 `410`。
- 非寫入區先讀本區副本；只有查無結果或暫時不可用，才依 timeout／流量預算回查 primary。寫入區的本區讀取本來就走 primary。只有權威端確認不存在才回可做短期負快取的 `404`；若無法確認，回不可快取的 `503`。回查設上限，避免大量 miss 或副本故障把 primary 打滿。

### 7.4 Cache strategy

| 層 | 資料 | Eviction/TTL | Correctness |
|---|---|---|---|
| Edge | 允許短暫停用延遲的熱門 redirect | 短 TTL，不得超過剩餘有效期；禁止過期後 serve stale | 僅效能最佳化；若驗證無法滿足有效期，該路徑停用快取 |
| Process local | instance hot set | LRU/LFU + TTL | optimization only |
| Regional Redis | regional working set | LFU/LRU + TTL | optimization only |
| Metadata DB | 全部 mapping | 明訂保留與清理政策 | source of truth |

不建立獨立 hot DB/cold DB；讓 access pattern 自動 promotion 到 cache。

Invalidation：

- 預設 immutable mapping，減少 stale-positive。
- 所有正向快取的 TTL 不得超過 `expiresAt - now`。服務端每次使用已快取 mapping 仍檢查 `expiresAt`；[Front Door 在部分情況可能回傳已到期的快取](https://learn.microsoft.com/en-us/azure/frontdoor/front-door-caching#cache-behavior-and-duration)，因此需要故障情境的實測證明，不符合期限的路徑一律不開 Edge caching。
- 一般停用以 version/tombstone、短 TTL 與 purge 限制收斂時間；purge 不當成同步保證。要求立即停用的連結從發行時就須繞過正向快取、讀權威狀態；查證失敗時拒絕轉址。
- 驗證 `302`／`307` 的 `X-Cache` 與回源次數、Base62 大小寫的快取隔離、停用 purge 與到期後行為；不能靠設定一個 TTL 就宣稱生效。

### 7.5 Analytics path

Redirect 不同步更新 click counter，避免 hot row/partition。同一筆成功轉址只選一個計數來源：

```text
MVP: Redirect Service events (origin only)
Global candidate: Front Door Access Logs (Edge hits and misses)
  -> Event Hubs -> async aggregation -> time/country stats + archive
```

- MVP 對外標註只統計回源成功轉址，不能推估全站點擊數。全球候選以 Edge access logs 為單一來源，篩選短鏈路徑上的成功 `302`/`307`；不再加計同一筆 origin event。
- Resource logs 不是無損事件流。先驗證事件識別欄位、涵蓋率、去重與合規留存；若產品要求無損稽核，需要另一個交付契約。
- 已收事件的聚合必須可去重或 replay。Analytics 故障不影響 redirect；遺失容忍度與 freshness 為 **【TBD】**。

### 7.6 Replication and consistency

候選：Cosmos DB single-write + Session、Cosmos Strong、Cosmos multi-write、Azure SQL single-primary + geo replicas，以及其他 distributed KV store。

**【目前偏好，尚待 benchmark】**

- Metadata 優先採 SQL single-primary + regional read replicas，同庫交易提交 mapping／冪等結果；產品／SKU、五年容量與 sharding 尚未定案。
- Cosmos single-write + Session 保留為比較 baseline；partition-local ACID 不要求全球 Strong reads。
- 非寫入區只在本區副本查無或暫時不可用時有限度回查 primary；replica visibility 與含回查的 redirect 延遲分開測。
- 目的地 immutable 不代表狀態不變；仍有停用與到期的 stale positive。
- 若要求「create success 後全球立即可讀」，重新評估權威讀取、等所需區域發布後才回應，或比較支援全球 Strong reads 的其他方案。
- SQL active geo-replication 是非同步；primary ACID 不保證 geo replica 已追上，也不保證 forced failover RPO=0。

> Cosmos DB replication 是持續進行，不是設定每 N 秒同步。Bounded Staleness 的 K/T 是最大允許落後界線，不是同步週期。

### 7.7 Retry, timeout, backpressure

- Client/API retry：exponential backoff with jitter。
- Create：只在有 idempotency key 時安全重試。
- DB/Redis timeout：短 timeout；超過 threshold 啟動 circuit breaker。
- Redis failure：降級讀 DB，但以 admission control 保護 DB。
- Event backlog：worker autoscale、backlog age alert、bounded buffer、analytics loss policy。
- Bulkhead：redirect、create、stats、analytics 使用獨立資源池與 concurrency limit。

### 7.8 Multi-region failover

1. **應用 origin 故障**：由 Front Door 將流量移至健康 origin，檢查剩餘回源容量及本區 SQL 讀取路徑；這不會提升 SQL replica 為 primary。
2. **SQL primary 故障**：建立路徑暫停接受不能確認的寫入。依 runbook 切到新 primary，確認單一寫入權威後才恢復；用相同冪等 key 判讀重試，不假定所有已確認交易都在新 primary。
3. **入口故障**：origin probe 不能替同一 hostname 切換整個 Front Door profile。入口切換另有 [容量與故障邊界](#79-global-ingress)。
4. **復原與回切**：分別驗證 redirect 和 create 的 RTO、已確認 mapping／冪等回應的 RPO，以及 cache/replica lag；回切前確認容量與錯誤預算。

RPO/RTO 必須由實測產生，不把雲端元件標稱值直接等同應用 SLA。

### 7.9 Global ingress

- **單一公開 hostname**：平均轉址＋建立約 **11.7 萬 RPS**，同時達到假設尖峰約 **116.9 萬 RPS**，都高於單一 AFD profile 的公告基準 **10 萬 RPS**。還要檢查各 PoP 的公告配額（1.5 萬 RPS／PoP／profile）；較高配額需向 Azure 確認，不假設已核准。Edge 命中只減少回源。
- **多 hostname 候選**：若產品允許，新短鏈可在發行時分配 `sNN.s.io`，保存 `publicHost`；原短鏈和冪等重試保留原 hostname。按尖峰、20% 餘裕和均勻分攤估算 **15 個 profiles**，不是部署數。需以 hostname × PoP 的真實分布、熱連結、create 入口及 Private Link 的區域叢集配額驗證。
- **同 hostname 的備援另做**：現有 hostname 不會隨新 hostname 自動分流或改掉。若必須承受整個 AFD 入口失效，評估保留同一 hostname／TLS 的替代入口（例如 DNS 切換到另一 CDN 或具 WAF 的入口）。必須驗證 DNS 快取、憑證、路由、回源餘裕與 RTO，不能把多 profiles 當成互備。

計算與條件見 [Azure 入口容量與 Cosmos 成本情境](azure-capacity-cost.md)。

## 8. Failure Handling

| Failure mode | 影響 | 偵測方式 | 自動復原/降級 | Policy | 資料風險 |
|---|---|---|---|---|---|
| App instance failure | 部分 request 中斷 | health probe、5xx、trace | LB 移除、重試其他 instance | fail over | create 靠 idempotency |
| Edge cache miss/eviction | origin load 增加 | hit ratio、origin RPS | local/Redis/DB fallback | fail open to origin | 無資料損失 |
| Local cache stale | 舊 redirect 或過期未生效 | version/TTL、synthetic test | 短 TTL、tombstone、purge | 高風險 fail closed | 可能 stale redirect |
| Redis unavailable | DB load 暴增 | timeout、connection error | circuit breaker、DB fallback、admission control | 受控 fail open | 可能 overload DB |
| Metadata DB throttling | P99/429 上升 | RU/CPU/IO/partition metrics | retry budget、autoscale、shed load | create fail closed | 無 silent overwrite |
| Hot partition/key | 特定 URL latency | partition metrics、heat map | edge cache、key isolation | fail over cache | 無資料損失 |
| Region outage | 區域不可用 | global probe、regional telemetry | Front Door reroute、DB failover | fail over | 弱一致可能有 RPO |
| Front Door 入口失效或達配額 | 特定 hostname 失敗 | 各 PoP／hostname 的探測與錯誤率 | 獨立入口切換方案待驗證；origin reroute 不適用 | 不將多 profiles 視為互備 | 已發行連結仍依賴同一 hostname |
| Replication lag | 新 URL 海外 404 或舊狀態 | visibility-lag probe | authoritative fallback、cache publish | 依 visibility SLO | stale negative/positive |
| ID generator clock rollback | duplicate/停止發號 | clock metric、duplicate alarm | logical clock、halt worker、new lease | fail closed | 避免 collision |
| Queue unavailable | analytics 延遲/遺失 | publish errors、backlog age | bounded buffer、retry、DLQ | redirect fail open | 可能遺失 click events |
| Worker duplicate | 統計高估 | dedup/reconciliation metric | eventId dedup、idempotent aggregate | n/a | 可修正重複 |
| Abuse/random scan | DB miss storm | 404 rate、cardinality | WAF/rate limit、negative cache | fail closed abusive clients | 無 metadata 損失 |
| Expiration cleanup delay | DB 留有 expired item | TTL lag | request path 檢查 `expiresAt` | fail closed | 僅延遲回收 |

## 9. Consistency and Correctness

### Authoritative atomicity / concurrency control 使用位置

- `shortCode` primary key／conditional create。
- Idempotency unique constraint；SQL baseline 在同庫 transaction 中與 mapping／原始回應一起提交。
- 狀態轉換 compare-and-set/version check。
- 權限與 owner validation。

上述要求不等於所有副本一律採全球 Strong reads；transaction scope、read visibility 與 failover durability 分別驗證。

### Eventual consistency 使用位置

- Regional cache propagation。
- Global replica visibility（SQL 非同步 geo-replication 或 Cosmos Session 對照）。
- 點擊 analytics 與聚合。
- Edge purge/invalidation。

### Correctness invariants

1. 一個 `shortCode` 最多對應一個 destination URL。
2. 在冪等保存窗口與已確認資料未因災難遺失的前提下，相同 `(ownerId, idempotencyKey, requestHash)` 回同一結果；跨災難保證需符合明訂 RPO。
3. 過期 URL 不得轉址；已確認停用回 `410`。一般連結的停用收斂上限待訂；需要立即停用的連結只由權威狀態決定。
4. Analytics failure 不影響 redirect correctness。
5. Cache 永遠不是 existence/uniqueness 的 authoritative source。

### Duplicate、out-of-order、partial failure

- Click event 使用 `eventId` dedup。
- 狀態變更使用 monotonic `version`。
- `occurredAt` 可能受 clock skew；同時保留 `receivedAt`。
- DB commit 後 response lost：由 idempotency record 回復原結果。
- 同 key 併發：unique constraint 衝突者 rollback mapping，再讀取勝出者結果。不同 URL／requestHash 不能誤當可重試的 code collision。
- Cache write 失敗不 rollback DB commit；下一次 read 再 cache-aside 補入。

### Reconciliation

- 比對 raw archive、consumer checkpoint 與 aggregate counts。
- 檢查 idempotency records 與 URL metadata orphan。
- 對 disable/expire 狀態做 synthetic redirect 驗證。
- Cadence 與容忍差異：**【TBD】**。

## 10. Security

### Authentication and authorization

- Create/stats/admin 使用 OAuth 2.0/OIDC。
- Service-to-service 使用 managed/workload identity。
- RBAC：`url.creator`、`url.viewer`、`url.admin`、`analytics.reader`。
- Redirect anonymous，但受 abuse controls。

### Encryption and secrets

- TLS in transit；DB/cache/queue encryption at rest。
- Secrets 放 managed secret store。
- Key/certificate rotation 與 least privilege。

### Abuse prevention

- URL scheme allowlist，至少限制 `http/https`。
- 防止 `javascript:`、`data:` 等危險 scheme。
- WAF、IP/API key rate limit、bot detection。
- 建立端 quota 與 tenant-level limits。
- External reputation service 的 fail-open/fail-closed policy：**【TBD】**。
- Obfuscated short code 降低 enumeration。

### Tenant isolation and privacy

- Owner/tenant 作 authorization boundary，不作 redirect partition key。
- Stats 只回必要聚合，不公開原始 IP。
- Geo country 可在 edge 轉成低敏感欄位；原始 IP retention 為 **【TBD】**。
- Admin/disable/ownership actions 寫 audit log。

## 11. Observability and Testing

### Metrics

Redirect：RPS、status、P50/P95/P99/P99.9、各層 cache hit ratio、DB fallback、stale/expired/disabled、per-region saturation。

Create：success/error、idempotency hit/conflict、ID generation latency、conditional conflict、rate limit。

Database：RU/s 或 CPU/data IO/log IO、throttling、hot partition、replica/visibility lag、request region。

Analytics：publish failure、queue ingress/egress、backlog count/age、dedup、DLQ、aggregate freshness。

### Logs and traces

- Correlation ID across edge、gateway、service、cache、DB。
- 完整敏感 URL query string 需 redaction/hash。
- 錯誤、tail latency、failover 提高 trace sampling。

### SLI/SLO

已知：redirect availability 99.99%、P99 < 50 ms。

待定：create availability/latency、global visibility lag、analytics freshness、RPO/RTO、error budget policy。

### Benchmark methodology

#### Request latency 與 visibility lag 分開測

- Request latency：單次 GET/POST end-to-end latency。
- Native replica visibility lag：從收到 `201` 到直接讀指定區域 replica 首次看見資料；探針繞過快取和 primary fallback，以同一計時來源記錄差值。
- 使用者可見性：用正式 redirect 路徑，包含 negative cache 與 fallback；另記錄 `404`／`503` 與轉址端到端 P99。
- Cosmos 對照才額外區分同 session 與不同 client/session；比較時固定相同交易保證、流量與 SLO。

#### Step load

```text
warm-up
-> 逐階增加 RPS
-> 每階段穩定量測
-> 找 P99、error、throttle 或 replication lag 明顯惡化的 saturation knee
```

Maximum Sustainable Throughput 定義為：在指定持續時間內，同時滿足 latency、error-rate、throttle budget 與 replication-lag SLO 的最大 RPS。

#### Cosmos consistency matrix

測 Strong、Bounded Staleness、Session、Consistent Prefix、Eventual，並做：

1. Equal cost：相同 provisioned RU/s。
2. Equal capacity：滿足相同 logical RPS/SLO 時的 RU/cost。

#### SQL Geo Replica benchmark

分開量 primary commit latency/TPS、secondary read latency/TPS、log hardening lag、redo queue/lag、application-visible lag。逐步提高 primary write TPS，找 secondary redo 跟不上時的 saturation knee。

#### Failure/chaos tests

- Kill app/cache instance。
- Redis outage。
- DB throttling。
- Region evacuation、forced DB failover。
- Queue unavailable/backlog。
- ID generator clock rollback。
- Cache purge failure、poison event。

記錄 RTO、observed RPO、failed/duplicate requests、tail latency 與 failback stability。

### Cost validation

固定 workload、冪等保存期與 SLO，比較 equal-cost throughput 與 equal-SLO monthly cost。SQL 先量每筆 mapping＋index 大小、log/IO 與副本，另計備份及分片的成本；不沿用 Cosmos RU 或每筆儲存假設。共用入口則依實測命中率、逐 profile/PoP 的分布及事件來源重算。[Azure 容量與成本](azure-capacity-cost.md)是情境試算；實際 SQL 月費、總成本與 AFD 大流量報價仍為 **【TBD】**。

## 12. Trade-offs

| 採用方案 | 替代方案 | 採用理由 | 缺點 | 失效條件 | 會改變決策的新證據 |
|---|---|---|---|---|---|
| Front Door/CDN 做 HTTP global routing | Traffic Manager | 能看 L7 path/response，可做 WAF、edge cache；Traffic Manager 只是 DNS steering | 成本與 vendor dependency | 非 HTTP 或只需 DNS steering | 實測容量、成本或 purge SLA 不符 |
| 多 hostname 分流（候選） | 保留單一 hostname＋調額或替代入口 | 可將新發行連結分散到不同 profile | 不會搬移舊連結，無法替原 hostname 自動備援 | 品牌要求單一 hostname、流量集中於熱連結 | hostname × PoP 回放與同 hostname 切換未達目標 |
| Distributed ID + Base62 + obfuscation | hash、random、auto-increment | 分散式唯一、跨 region 發號 | clock/worker 管理 | 無法安全處理 clock rollback | Random + conditional insert 更簡單且成本可接受 |
| DB 是 source of truth | CDN/Redis 判斷 existence | Cache miss 不代表不存在；唯一性需 authoritative store | DB 承擔 miss traffic | miss ratio 過高 | 出現可負擔的 authoritative edge lookup |
| 多層 cache | 單一 Redis、cache all | 依 working set 自動形成冷熱層 | invalidation 複雜 | hit ratio 不佳或一致性太強 | Trace 顯示單層已足夠 |
| LFU/LRU working set | 全資料常駐 | 1,825 億資料不適合全 cache | cold lookup 較慢 | access 近似均勻 | 真實 trace 顯示均勻分布 |
| Default 302/307 | 301 | 保留 disable/expire/abuse 控制 | cache 效益較低 | URL 永久不可撤銷 | 產品明確保證 immutable/不可撤銷 |
| Async analytics | Sync counter update | 避免 hot row、隔離 failure | eventual、duplicate、可能 event loss | 每次點擊必須同步 durable | 需要 financial-grade exact count |
| Immutable mapping | 可修改 destination | 避免 stale-positive 與 purge 複雜度 | 產品彈性較低 | Edit 是核心需求 | Versioned mapping + purge 可證明達 SLA |
| SQL-first + async read replicas（待驗證） | Cosmos Session/Strong、multi-write | 同庫交易原子提交 mapping／冪等結果，降低復原複雜度 | global visibility 非立即；索引、log、容量與 sharding 成本 | 單庫容量不足或 replica SLO 不符 | 相同 correctness/SLO 下 NoSQL 分區模型更簡單或成本更低 |
| 請求冪等，不做全站 URL 去重 | 每個 URL 全站只留一筆 | 保留 owner、活動、到期時間與統計邊界 | 不同請求仍可能指向同 URL；冪等紀錄有保存成本 | 產品要求同 owner 重用短鏈 | 明訂內容相等、正規化與 expired/disabled 重用政策 |
| 僅快取權威 `404` | 每次 miss 打 DB | 降低重複的不存在查詢 | 仍需限制首次回查；舊 `404` 可能暫存 | visibility SLA 很嚴格 | Publish/invalidation 無法在目標內清除舊 `404` |

## 13. Open Questions

1. Global visibility SLA：create 成功後另一 Region 的新 client 最晚多久可 redirect？
2. SQL-first 的 tier／索引／容量與 sharding 是否可行？Cosmos 在相同交易保證、冪等窗口與 SLO 下是否更佳？
3. 10× peak 是否成立？
4. Average metadata/event size。
5. Cache hit ratio、working set 與 regional locality。
6. 是否允許修改 destination？
7. Analytics freshness、loss budget 與 retention。
8. RPO/RTO。
9. Abuse/reputation dependency failure policy。
10. Owner listing/query model。
11. Deletion/privacy policy。
12. Edge purge 最壞 convergence。
13. Idempotency retention、cleanup 與跨 failover 的不重複保證範圍。
14. 是否新增 owner-scoped URL 內容去重？目前預設不啟用。
15. 產品是否允許多 hostname？既有 hostname 的入口切換與單一熱連結需要承受多少流量？

## 14. Evolution Plan

### MVP

- 單 Region。
- Create/redirect API。
- 單一 metadata store + distributed cache。
- Snowflake-like ID + Base62。
- 基本 idempotency 與 async click event。
- 不允許修改 destination。

### Scale-up version

- Process-local + regional cache。
- Event stream partitioning 與聚合。
- Edge CDN/WAF/rate limit。
- Partition/hot-key dashboard。
- Load/stress/soak benchmark。
- Negative caching 與 abuse protection。

### Production-ready global version

- Multi-region service deployment。
- Database replication/consistency benchmark。
- 明確 global visibility 與停用收斂 SLO。
- 驗證入口、應用 origin 與 SQL primary 各自的 failover/failback。
- Chaos、RPO/RTO、capacity test。
- Privacy、audit、reconciliation。
- Error budget、on-call alerts、cost/headroom policy。

### Future extensions

Custom aliases/domains、QR code、tiered analytics、safe browsing、tenant-specific domains/quotas，以及能證明 cache invalidation SLA 後再導入的 editable links。

## 15. Interview Summary

使用 [離線互動架構圖](presentation.html)；30 分鐘面試先用 3 分鐘走完主線，不必部署 live 環境。把服務規格與價格留給追問。

| 時間 | 畫面重點 | 一句話 |
|---|---|---|
| 0:00–0:20 | 三個決策 | 100:1 的讀寫比讓讀寫分流：多層快取就近回應、SQL 同庫交易保障冪等、入口流量用多個 Front Door profile 分攤。 |
| 0:20–0:50 | Client 轉址 | Client 送 `GET`；未命中 Edge 才查本機 L1、Redis、就近 SQL。回 `302` 與 `Location` 後，Client 自行向目的地送下一個請求。 |
| 0:50–1:25 | 建立與短碼 | Client 送 `POST` 與冪等 key；服務驗證、發號、同庫提交後回 `201`。提交成功但回應遺失時，用原 key 取回同一短鏈。 |
| 1:25–2:15 | 資料庫選型 | 圖例對照 SQL 的同庫交易與 Cosmos 的分區內交易：本案先用 SQL 讓短碼對應與冪等結果一起提交；Cosmos 原生分區擴展，但原分區鍵不能把兩筆資料放在同一批次。 |
| 2:15–2:45 | 系統瓶頸 | 全站平均約 11.7 萬 RPS，高於單一 AFD profile 的公告上限 10 萬 RPS。建立時固定 hostname 與短碼，多 AFD 分攤新連結；Traffic Manager ＋備援 CDN 才能保留原網址切換入口，但有 DNS 收斂與跨 CDN 維運成本。 |
| 2:45–3:00 | 收尾 | 回到讀取、寫入、入口的取捨；說清楚哪些已由單區 PoC 驗證，哪些仍是全球設計假設。 |

**追問備用：** [第 04 章](presentation.html#database)可展開 Azure SQL／Cosmos DB 比較表；[附錄：Azure 實測](presentation.html#evidence)分列單區 PoC 的功能驗證、讀取壓測與待執行的重測，不算入 3 分鐘主線。深入討論見[資料庫選型](database-selection.md)與 [Azure 入口容量](azure-capacity-cost.md)。

## Validation Status

Japan East 單區 PoC：[功能測試 9 項通過](poc/e2e-result.json)；[讀取壓測](poc/load-result.json)的 P99 在 25 RPS 為 25.5 ms、75 RPS 為 94.0 ms、150 目標 RPS 為 127.4 ms。只有第一檔符合 `<50 ms`；未驗證全球 SLO。

P50 維持在約 11–13 ms，表示變慢的主要是尾端請求。三個 30 秒階段共有 7,497 次成功、0 次錯誤、3 次未送（全在 150 RPS）。壓測只量端到端時間，不能判定是哪一層拖慢；下一輪先用相同拓撲重跑各 5 分鐘的基準，再分段量測及逐項比較 SQL 連線池和副本數。執行方式見 [PoC 壓測說明](poc/README.md#non-functional-redirect-latency)；尚無重測結果。

| 優先驗證 | 怎麼驗證與何時改設計 |
|---|---|
| 建立正確性 | 併發送同 key、模擬已提交但回應遺失；應只有一筆 mapping，原 key 回原結果，不同 body 回 `409`。 |
| Edge 與入口 | 驗證 `302`/`307` 快取、到期／停用以及 origin 故障；回放 hostname × PoP 流量與 95%／90%／不快取情境，超額就不能採用該入口方案。 |
| SQL 容量與成本 | 先按實測 row/index 大小判斷是否連存量都超過單庫上限，再量 TPS、commit P99、log IO、replica redo。若需分片，驗證兩筆資料共置與全域唯一性，再按同樣 SLO 比較 Cosmos 成本。 |
| 跨區與故障切換 | 分離測原生 replica 可見性、使用者 P99、入口與 DB 的 RTO/RPO。允許的可見性延遲、停用收斂與 RPO/RTO 門檻須先由產品定義。 |
| 統計覆蓋 | 模擬 Edge hit、miss、事件遺失與重送，確認數量不重算、來源涵蓋率與統計延遲符合產品契約。 |
