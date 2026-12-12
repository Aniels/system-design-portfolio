# Design a Global URL Shortener

## Status

**Design complete; validation pending**

本版以單一 Azure Front Door Standard profile 為入口，保留全球讀取、100:1 讀寫比與五年保存期。先驗證 Azure SQL Database 單主寫入，再按實測結果決定是否引入 NoSQL。容量假設見 §3，資料庫選型與雲端 SWOT 見 §12.1、§12.2。

> 標記：
>
> - **【已確認事實】**：題目明確提供、官方文件可查，或可由提供數字直接計算。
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
6. 過期、停用或不存在的 short code 不得導向目的地。
7. 建立 API 支援 idempotency，避免 retry 產生多筆 URL。
8. 點擊統計失敗不得拖垮 redirect hot path。

### Non-functional requirements

| 目標 | 狀態 | 說明 |
|---|---|---|
| Redirect P99 latency | **【已確認事實】< 50 ms** | 題目提供；應以 end-to-end 測試驗證 |
| Redirect availability | **【已確認事實】99.99%** | 題目提供 |
| URL retention | **【已確認事實】至少 5 年** | 題目提供 |
| Redirect throughput | **【設計假設】每日 5,000 萬次** | 平均約 578.70 RPS |
| Create throughput | **【設計假設】每日 50 萬次** | 平均約 5.79 次建立/s，一次建立含多次資料操作 |
| Peak factor | **【設計假設】10× average** | 尚未由流量資料確認 |
| Durability | **【TBD】** | 需定義 metadata 與 analytics 的 RPO/RTO |
| Global visibility after create | **【TBD】** | 需 benchmark 決定是否承諾 1 秒內全球可讀 |
| Destination mutability | **【設計假設】預設 immutable** | 降低 stale-positive 與 cache invalidation 風險 |
| Analytics freshness | **【TBD】** | 未定義秒級或分鐘級 freshness |

### Consistency requirement

- `shortCode` 唯一性：authoritative write operation 內必須 strong。
- 同一 create request 的重試：必須 idempotent。
- Redirect metadata：區域快取與非同步副本可能落後，須分別定義新建可見時間與撤銷期限。
- Analytics：允許 eventual consistency 與 at-least-once delivery，靠 deduplication/reconciliation 修正。

## 3. Scale Estimation

### Request rate

**【由新需求推算】**

```text
Create average QPS = 500,000 / 86,400 ≈ 5.79
Redirect average QPS = 50,000,000 / 86,400 ≈ 578.70
```

**【設計假設】10× peak factor：**

```text
Create peak QPS = 5,000,000 / 86,400 ≈ 57.87
Redirect peak QPS = 500,000,000 / 86,400 ≈ 5,787.04
```

### 單一 Front Door 的入口預算

【事實】[Azure 服務限制](https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/azure-subscription-service-limits)（2026-12-13 查閱，Azure Front Door Standard and Premium）列出每 profile 100,000 RPS、每 profile 每 PoP 15,000 RPS。本案不依賴調額，也不假設全球流量均分。

| 同時發生的流量 | 峰值預算 |
|---|---:|
| Redirect | 5,787.04 RPS |
| Create | 57.87 RPS |
| Stats、管理、重試、無效請求與其他入口流量合計（假設） | 1,000 RPS |
| 加總後向上取整 | **6,845 RPS** |

即使全部集中在同一 PoP，也只占該上限 45.6%，占 profile 上限 6.85%。選擇這組日量是為了在 10 倍峰值時仍保留約一半單點容量。快取命中只減少回源，不能從入口請求數扣除。

【失效條件】若峰值達 25 倍且其他流量維持 1,000 RPS，合計約 15,612 RPS，在單點集中情境下超額。日均值無法限制秒級突發。監控入口總量與最忙 PoP，超過 12,000 RPS（內部預警線）就重新評估活動流量、非核心配額及調額時程。不能假定 WAF 可消除抵達入口前的負載。

【驗收】用實際 trace 替換尖峰與其他流量假設。在核准範圍內測正常分布、集中、區域切換及冷快取；比對 client、edge、origin 計數，納入連線丟失、錯誤跳轉、假 404 與逾時。單一 profile 可有多區後端，但共用入口仍是共同故障點。容量推算無法證明端到端 P99 或可用性。

### URL count

```text
500,000/day × 365 × 5 = 912,500,000
```

以每年 365 天且不提前刪除估算，五年累積約 **9.125 億筆 URL mapping**。

### Storage

單筆 URL metadata 大小未在討論中確認，因此不提供虛假總容量。

```text
Metadata storage
= 912.5M × average serialized item size × replication factor
```

待量測：`shortCode`、`destinationUrl`、`ownerId`、timestamps、status、version、policy flags、DB/index overhead。

### Bandwidth

Redirect response bytes、URL 長度分布與 TLS/header overhead 未確認。

```text
Egress = redirect RPS × average response bytes
Analytics ingress = event rate × average event size
```

若每次成功 GET 轉址發一筆事件，平均約 578.70 events/s。Event schema 大小、batch、採樣與 retention 皆為 **【TBD】**。

### Cache capacity

依活躍工作集估算 cache，五年累積的 9.125 億筆不必全部常駐。

```text
Cache memory
= working-set entries × memory per entry × replication/headroom
```

基準讀取路徑如下。

1. Edge：只做路由與防護，不快取可撤銷的 redirect response。
2. Process-local cache：instance hot set。
3. Regional distributed cache：regional warm set。
4. Database：完整 source of truth。

Cache hit ratio、working-set size、entry overhead 與 regional locality 必須由 trace-driven benchmark 驗證。

### Queue capacity

10× peak 約 5,787.04 events/s，尚未計入重送與重播。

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
Location: /v1/urls/k3FW91Pa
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

### Redirect

```http
GET /k3FW91Pa
```

```http
HTTP/1.1 302 Found
Location: https://example.com/a/very/long/path
Cache-Control: no-store
```

錯誤：

- `404 SHORT_CODE_NOT_FOUND`
- `410 SHORT_CODE_EXPIRED`
- `410 SHORT_CODE_DISABLED`
- `429 RATE_LIMITED`
- `503 REDIRECT_DEPENDENCY_UNAVAILABLE`

**【已採用決策】** 預設使用 `302` 或 `307`，避免 `301` 被 browser/intermediary 長期快取後，使停用、expiration 或 abuse response 失效。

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

- Primary key：`shortCode`。
- SQL 基準以區分大小寫的 `shortCode` 作主鍵（Base62 的 A 與 a 不同）。Cosmos DB 候選以 `/id` 分割，`id = shortCode`。
- 主要查詢：point lookup by `shortCode`。
- Owner listing 若納入需求，SQL 可評估 `(ownerId, createdAt)` 索引，Cosmos DB 則測跨分割查詢或額外讀取模型。
- Unique constraint：authoritative store 的 conditional create。
- Mapping 預設 immutable；狀態可由 `active -> disabled/expired`。
- 到期停止跳轉，清理工作另依保存政策執行。request path 仍須檢查 `expiresAt`。
- URL metadata 至少保留 5 年；analytics retention/privacy policy 為 **【TBD】**。

### Idempotency record

```json
{
  "id": "<ownerId>:<idempotencyKey>",
  "ownerId": "usr_123",
  "requestHash": "...",
  "shortCode": "k3FW91Pa",
  "responseStatus": 201,
  "createdAt": "...",
  "expiresAt": "..."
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

```mermaid
flowchart TB
    Client[Global Client] --> Edge[One Azure Front Door Standard profile + WAF]
    Edge --> Gateway[Regional Gateway / Load Balancer]
    Gateway --> Redirect[Redirect Service]
    Gateway --> Create[Create URL Service]
    Gateway --> Stats[Stats API]

    Redirect --> L1[Process-local LRU/LFU Cache]
    L1 -->|miss| L2[(Regional Managed Redis)]
    L2 -->|miss| Metadata[(Azure SQL Database primary)]
    Create --> IdGen[Distributed ID Generator]
    IdGen -->|candidate code| Create
    Create -->|atomic commit| Metadata

    Redirect -. async click event .-> Queue[(Event Stream / Queue)]
    Queue --> Worker[Analytics Worker / Stream Processor]
    Worker --> Aggregate[(Analytics Aggregate Store)]
    Worker --> Archive[(Raw Event Archive)]
    Stats --> Aggregate

    Metadata -. optional async replication .-> Replica[Geo-secondary for DR]
    Obs[Metrics / Logs / Traces / Alerts] --- Edge
    Obs --- Gateway
    Obs --- Redirect
    Obs --- Create
    Obs --- Queue
    Obs --- Worker
    Obs --- Metadata

    Abuse[External Abuse / Reputation Dependency] -. policy signal .-> Create
```

### 元件責任

- **Front Door**：一個 profile 負責全球路由與 WAF，停用 redirect response cache，確保成功轉址可由 origin 記錄。
- **Redirect Service**：讀 metadata、檢查 status/expiration、回 redirect。
- **Create Service**：驗證 URL、idempotency、產生 code、conditional insert。
- **Local/Regional cache**：hot/warm working set；不是 source of truth。
- **Metadata DB**：完整 mapping、唯一性與 durability。
- **Event stream/worker**：把 analytics 與 redirect 解耦並聚合統計。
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
- DB conditional insert 作最後 correctness guard。
- Clock rollback、worker ID lease 與 sequence overflow 必須測試。

### 7.2 Create path

```text
Client
-> Edge/Gateway
-> AuthN/AuthZ + rate limit
-> Validate URL / expiration
-> Begin SQL transaction and claim unique (ownerId, idempotencyKey)
-> Generate distributed ID
-> Obfuscation then Base62
-> Insert mapping and save replayable response in the same transaction
-> Commit before any optional cache population
-> Return 201
```

- 相同 key 的並行請求由唯一約束仲裁。衝突後回滾並讀取已提交結果，比對 requestHash 後重播或回 409。提交結果未知時先查原 key，詳見 §12.1。
- Code conflict 時產生新 ID 並有限次 retry。
- Retry 超限回 `503`，不得無限重試。

### 7.3 Redirect path

```text
Client
-> Front Door routing (no redirect response cache)
-> Process-local cache
-> Regional Redis
-> Metadata DB point read
-> validate status and expiresAt
-> cache-aside populate
-> return 302/307
-> asynchronously emit click event
```

Cache miss：

1. Local miss。
2. Redis miss。
3. DB point read。
4. Found：依剩餘 TTL 寫入 Redis/local。
5. 僅權威來源確認不存在才短暫 negative cache。新建後清除對應項目；副本 miss、逾時或未知狀態不可直接當 404。
6. Expired/disabled：回 `410`，並 cache 短 TTL tombstone。

### 7.4 Cache strategy

| 層 | 資料 | Eviction/TTL | Correctness |
|---|---|---|---|
| Edge | 不保存 redirect response | 路由關閉快取，回 `no-store` | 所有跳轉經 origin |
| Process local | instance hot set | LRU/LFU + TTL | optimization only |
| Regional Redis | regional working set | LFU/LRU + TTL | optimization only |
| Metadata DB | 全部 mapping | retention/TTL policy | source of truth |

不建立獨立 hot DB/cold DB；讓 access pattern 自動 promotion 到 cache。

Invalidation：

- 預設 immutable mapping，減少 stale-positive。
- Disable/expiration event 可 fan-out purge，但 purge 是加速，不是唯一 correctness 機制。
- Cache TTL 不得超過 `expiresAt - now`。
- 高風險 disable 可縮短 TTL 或採 versioned/tombstone lookup。
- 若重新啟用 edge cache，須先證明撤銷時限與 edge hit 計數完整性。

### 7.5 Analytics path

Redirect 不同步更新 click counter，避免 hot row/partition。

```text
Redirect Service
-> non-blocking event emission
-> Event Stream
-> Stream Processor
-> time/country aggregates
-> raw archive
```

- Queue/event bus 預設 at-least-once。
- `eventId` 用於 deduplication。
- Aggregate update 必須 idempotent 或可 replay。
- Analytics failure 時 redirect 仍成功；buffer 滿時的 loss policy 為 **【TBD】**。

### 7.6 Replication and consistency

候選：Cosmos DB single-write + Session、Cosmos Strong、Cosmos multi-write、Azure SQL single-primary + geo replicas，以及其他 distributed KV store。

**【本版基準，待 benchmark】**

- Azure SQL Database 單主寫入，快取 miss 先讀 primary。以實測決定是否增加區域讀副本。
- Cosmos DB single-write + Session 作為對照組，切換條件見 §12.1。
- 若引入讀副本，miss 在預算內回查 primary。讀到舊 active 也有風險，須另驗證撤銷狀態。
- Destination 不可變，但狀態可變。撤銷資訊超出允許時效時回查權威狀態，無法確認時回 503 並計入可用性損失。
- 若要求「create success 後全球立即可讀」，考慮 Strong 或把 global publish 完成納入 acknowledgment。

> Cosmos DB replication 是持續進行，不是設定每 N 秒同步。Bounded Staleness 的 K/T 是最大允許落後界線，不是同步週期。

### 7.7 Retry, timeout, backpressure

- Client/API retry：exponential backoff with jitter。
- Create：只在有 idempotency key 時安全重試。
- DB/Redis timeout：短 timeout；超過 threshold 啟動 circuit breaker。
- Redis failure：降級讀 DB，但以 admission control 保護 DB。
- Event backlog：worker autoscale、backlog age alert、bounded buffer、analytics loss policy。
- Bulkhead：redirect、create、stats、analytics 使用獨立資源池與 concurrency limit。

### 7.8 Multi-region failover

1. Front Door 健康檢查發現 region 不健康。
2. 停止導入新流量並切到健康 region。
3. 檢查 SQL primary 連線與可寫狀態；應用區域切換不代表資料庫已切換。
4. Single-write store 依 runbook 執行 write-region failover。
5. 驗證 redirect、create、acknowledged writes、cache/replica staleness。
6. Failback 前確認 replication lag、capacity 與 error budget。

RPO/RTO 必須由實測產生，不把雲端元件標稱值直接等同應用 SLA。

## 8. Failure Handling

| Failure mode | 影響 | 偵測方式 | 自動復原/降級 | Policy | 資料風險 |
|---|---|---|---|---|---|
| App instance failure | 部分 request 中斷 | health probe、5xx、trace | LB 移除、重試其他 instance | fail over | create 靠 idempotency |
| Front Door 設定錯誤 | 多區同時失聯 | 外部探針與入口記錄 | 回復已驗證的路由與 WAF 設定 | 暫停發布 | 多區 origin 無法隔離入口故障 |
| Local cache stale | 舊 redirect 或過期未生效 | version/TTL、synthetic test | 短 TTL、tombstone、purge | 高風險 fail closed | 可能 stale redirect |
| Redis unavailable | DB load 暴增 | timeout、connection error | circuit breaker、DB fallback、admission control | 受控 fail open | 可能 overload DB |
| Metadata DB throttling | P99/429 上升 | RU/CPU/IO/partition metrics | retry budget、autoscale、shed load | create fail closed | 無 silent overwrite |
| Hot key | 特定 URL latency | key sampling、heat map | local cache、合併同鍵回源 | 限制回源 | 無資料損失 |
| Region outage | 區域不可用 | global probe、regional telemetry | Front Door reroute、DB failover | fail over | 弱一致可能有 RPO |
| Replication lag | 新 URL 海外 404 或舊狀態 | visibility-lag probe | authoritative fallback、cache publish | 依 visibility SLO | stale negative/positive |
| ID generator clock rollback | duplicate/停止發號 | clock metric、duplicate alarm | logical clock、halt worker、new lease | fail closed | 避免 collision |
| Queue unavailable | analytics 延遲/遺失 | publish errors、backlog age | bounded buffer、retry、DLQ | redirect fail open | 可能遺失 click events |
| Worker duplicate | 統計高估 | dedup/reconciliation metric | eventId dedup、idempotent aggregate | n/a | 可修正重複 |
| Abuse/random scan | DB miss storm | 404 rate、cardinality | WAF/rate limit、negative cache | fail closed abusive clients | 無 metadata 損失 |
| Expiration cleanup delay | DB 留有 expired item | TTL lag | request path 檢查 `expiresAt` | fail closed | 僅延遲回收 |

## 9. Consistency and Correctness

### Strong consistency 使用位置

- `shortCode` conditional create。
- Idempotency record 唯一性。
- 狀態轉換 compare-and-set/version check。
- 權限與 owner validation。

### Eventual consistency 使用位置

- Regional cache propagation。
- 非同步 geo-secondary 的可見時間。
- 點擊 analytics 與聚合。
- 區域快取失效通知。

### Correctness invariants

1. 一個 `shortCode` 最多對應一個 destination URL。
2. 相同 `(ownerId, idempotencyKey, requestHash)` 回同一結果。
3. 過期/停用 URL 不應在 authoritative read 後 redirect。
4. Analytics failure 不影響 redirect correctness。
5. Cache 永遠不是 existence/uniqueness 的 authoritative source。

### Duplicate、out-of-order、partial failure

- Click event 使用 `eventId` dedup。
- 狀態變更使用 monotonic `version`。
- `occurredAt` 可能受 clock skew；同時保留 `receivedAt`。
- DB commit 後 response lost：由 idempotency record 回復原結果。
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
- Visibility lag：`firstVisibleAtInRegion - writeAckAt`。
- Session consistency 分別測同 session 與不同 client/session。
- Strong consistency 主要比較 write latency；弱一致額外比較 stale window。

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

1. 固定 RU/s 與區域配置比較吞吐，再以完整月費比較相同成本。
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

成本比較固定 workload 與 SLO，分成 equal-cost throughput 與 equal-SLO monthly cost；DB、cache、edge egress、queue、archive、observability 分項。尚未實測與報價，全部 **【TBD】**。

## 12. Trade-offs

| 採用方案 | 替代方案 | 採用理由 | 缺點 | 失效條件 | 會改變決策的新證據 |
|---|---|---|---|---|---|
| 單一 Front Door profile | 多入口 | 符合 §3 的集中尖峰預算 | 共用配置風險 | 單點超額或要求入口獨立容錯 | 流量實測、故障演練 |
| Distributed ID + Base62 + obfuscation | hash、random、auto-increment | 分散式唯一、跨 region 發號 | clock/worker 管理 | 無法安全處理 clock rollback | Random + conditional insert 更簡單且成本可接受 |
| DB 是 source of truth | CDN/Redis 判斷 existence | Cache miss 不代表不存在；唯一性需 authoritative store | DB 承擔 miss traffic | miss ratio 過高 | 出現可負擔的 authoritative edge lookup |
| 多層 cache | 單一 Redis、cache all | 依 working set 自動形成冷熱層 | invalidation 複雜 | hit ratio 不佳或一致性太強 | Trace 顯示單層已足夠 |
| LFU/LRU working set | 全資料常駐 | 只保留活躍資料 | cold lookup 較慢 | access 近似均勻 | 真實 trace 顯示均勻分布 |
| Default 302/307 | 301 | 保留 disable/expire/abuse 控制 | cache 效益較低 | URL 永久不可撤銷 | 產品明確保證 immutable/不可撤銷 |
| Async analytics | Sync counter update | 避免 hot row、隔離 failure | eventual、duplicate、可能 event loss | 每次點擊必須同步 durable | 需要 financial-grade exact count |
| Immutable mapping | 可修改 destination | 避免 stale-positive 與 purge 複雜度 | 產品彈性較低 | Edit 是核心需求 | Versioned mapping + purge 可證明達 SLA |
| SQL 單主交易 | Cosmos DB | 同時約束請求鍵與短碼 | 遠距 miss 與主庫寫入壓力 | 等成本下無法達標 | §12.1 的對照實驗 |
| Negative cache | 每次 miss 打 DB | 抵抗 random-code scan | 新建 URL 可能短暫 stale negative | visibility SLA 很嚴格 | Publish/invalidation 無法清除 negative cache |

### 12.1 SQL 還是 NoSQL？先看哪幾筆資料必須一起成功

**【決策】以 Azure SQL Database 單主作為 URL 與請求紀錄的第一個驗證方案。** 點擊事件繼續走獨立串流，避免熱門連結的計數更新與建立、停用爭用同一列。比較對象是 Azure Cosmos DB for NoSQL，以下限制不代表所有 NoSQL 產品。

【推論】尖峰約 58 次建立/s，但五年有 9.125 億筆資料。若每筆邏輯內容平均 1 KiB，約 934.4 GB（十進位），還要加索引、請求紀錄、備份及副本。這是尺寸敏感度算例，不能據此選定 SKU。若 local hit 50%、Redis 對剩餘流量 hit 90%，尖峰約 289 次 SQL 查詢/s；Redis 失效約 2,894 次/s，兩層全冷約 5,787 次/s。此處只計算 mapping 查詢，額外狀態驗證與重試需分開計量。

| 決策維度 | Azure SQL Database | Cosmos DB for NoSQL |
|---|---|---|
| 以短碼查網址 | 主鍵精確查詢，量測索引與資料頁 I/O | 讓 id 與 partition key 都等於短碼，走 point read |
| 同時防重與保證短碼唯一 | 同庫交易加兩組唯一約束 | 以短碼及請求鍵分別定位時，不能直接用同分割區 transactional batch 一次提交 |
| 使用者歷史查詢 | 可增加 owner 與時間索引，代價是額外寫入 | 依短碼分割時需跨分割查詢，或維護 owner 讀取模型 |
| 跨區讀取 | 主庫遠距延遲，非同步副本可能讀到舊狀態 | 可測區域讀取及不同一致性等級，仍須驗證匿名讀取和撤銷延遲 |
| 容量與成本 | 看 CPU、data/log I/O、連線、儲存與副本 | 看每次操作 RU、分割區偏斜、索引與複寫區域 |
| 維運負擔 | 管理索引、交易競爭與主庫復原 | 管理分割策略、限流重試及跨分割工作流程 |

#### 反例與交易邊界

兩個相同請求同時查到 key 不存在，分別取得不同短碼，即使兩次 shortCode insert 都成功，仍然違反冪等。SQL 基準用以下程序避免這種結果。

1. 要求非空的請求鍵。交易內先寫入請求表，以 `UNIQUE(ownerId, idempotencyKey)` 仲裁，保存規範化輸入的 hash。
2. 以區分大小寫的 `PRIMARY KEY(shortCode)` 插入 mapping，將短碼與可重播的回應寫回請求表，兩表一起 commit。短碼衝突則回滾整筆並有限重試。
3. 若請求鍵衝突，回滾後從 primary 讀已提交紀錄。相同 hash 重播，異值回 409。若結果仍未知，保留原 key 並有限重試，禁止換 key 盲目建立。
4. 只有在約定的冪等保存期內保證重播。跨區強制切換若遺失已確認交易，需先核對寫入再開放 create。SQL 交易本身不保證跨區 RPO 為零。

【替代方案】如果瓶頸只在跨區讀取，可先用 SQL 同交易 outbox 發布版本化變更，再由 Cosmos DB 維護 shortCode 讀取模型。按版本去重，保留停用 tombstone，拒絕舊事件覆寫。這會增加事件延遲、補償與兩套儲存成本。若改成純 Cosmos DB，須先展示請求鍵與短碼如何共同定位，或用可復原的預留流程處理中途失敗。

#### 什麼結果會改變決策？

- 固定資料大小、熱門度、區域分布及月費，重播 warm、冷啟動、Redis 故障與跨區切換。只算端到端正確轉址，分區報 P99、錯誤率、撤銷延遲及每百萬次正確轉址成本。
- 以 100 個同鍵請求並行，注入 commit 後斷線。驗收只產生一筆 mapping、同內容回同一短碼、異內容回 409。另測大小寫相異短碼及舊事件晚到。
- 若 SQL 已達 SLO 且成本可接受，保留單庫。若 SQL 的跨區查詢使 P99 持續超標，先比較讀副本；若 Cosmos DB 在同等正確性、復原與成本條件下能達標，再採用讀取模型。若瓶頸是用戶到入口的網路延遲，換資料庫無法解決。

【官方依據，2026-12-13 查閱】[SQL 唯一約束](https://learn.microsoft.com/en-us/sql/relational-databases/tables/unique-constraints-and-check-constraints?view=sql-server-ver17) · [Azure SQL 非同步異地複寫](https://learn.microsoft.com/en-us/azure/azure-sql/database/active-geo-replication-overview?view=azuresql) · [Cosmos DB transactional batch 範圍](https://learn.microsoft.com/en-us/azure/cosmos-db/transactional-batch)

### 12.2 雲端服務 SWOT｜哪些能力值得交給供應商？

【比較範圍】假設小型團隊要服務全球讀者。比較 Azure 託管入口、資料庫、快取及事件管線，與自行在 VM 上營運反向代理、資料庫、快取及訊息系統。兩者使用相同流量、保存與可用性目標，並計入值班人力。

| 面向 | 對短網址服務的影響 | 決策與檢驗方式 |
|---|---|---|
| S 優勢（內部能力） | 用一個入口管理路由及 WAF，Azure SQL 提供自動備份。團隊可集中處理短碼、撤銷和事件正確性 | 以 IaC 重建測試環境，從備份還原 mapping 與請求表，量測人工時數、RTO 與實際資料缺口 |
| W 劣勢（內部限制） | 共用 profile 放大配置錯誤，依賴供應商路由與資料 API。小流量下多區副本及快取仍有固定成本 | 分批驗證 WAF 規則並保存可回復版本。對比單區、備援區與多區常駐的完整費用 |
| O 機會（外部變化） | 海外活動或新市場可能帶來區域流量，託管服務可縮短新增區域的準備工作 | 先用外部探針找出慢區，試開區域服務。只有當正確轉址 P99 改善且增量成本可接受才長期保留 |
| T 威脅（外部風險） | 供應商入口事故、額度或價格變動、惡意流量均可能影響全站或推高費用 | 外部監測與費用告警、額度複查、入口失效演練。驗證可匯出短碼與停用紀錄並在替代環境復原 |

**【決策】先採託管入口、SQL 與區域快取，按量測結果加入本機快取或副本。** 保留自有網域控制權、可攜資料格式與獨立還原腳本。單一入口故障時，多區 origin 仍可能完全不可達；若業務要求在整個入口供應商故障時維持服務，就必須重談單一入口限制。切換 DNS 仍受記錄快取與憑證部署影響。

**成本驗證**：每 30 天約 15 億次轉址與 1,500 萬次建立。估算月總成本時納入入口請求、回應流量、運算、資料庫與備份、Redis、事件、日誌、跨區傳輸及值班。用總成本除以成功且正確的轉址百萬次數，作為含建立與營運分攤的單位成本。另做流量減半、日誌量翻倍與備援常駐的敏感度分析。未取得區域、SKU、折扣與人工成本前，不宣稱任一方案較便宜。

【官方依據，2026-12-13 查閱】[Front Door 能力](https://learn.microsoft.com/en-us/azure/frontdoor/front-door-overview) · [Azure SQL 自動備份](https://learn.microsoft.com/en-us/azure/azure-sql/database/automated-backups-overview?view=azuresql)

## 13. Open Questions

1. Global visibility SLA：create 成功後另一 Region 的新 client 最晚多久可 redirect？
2. Database selection：Cosmos consistency/multi-write 或 SQL Geo Replica，何者在相同 SLO 下較佳？
3. 10× peak 是否成立？
4. Average metadata/event size。
5. Cache hit ratio、working set 與 regional locality。
6. 是否允許修改 destination？
7. Analytics freshness、loss budget 與 retention。
8. RPO/RTO。
9. Abuse/reputation dependency failure policy。
10. Owner listing/query model。
11. Deletion/privacy policy。
12. 可接受的全球停用期限與失聯期間的可用性損失。

## 14. Evolution Plan

### MVP

- 一個 Front Door Standard profile，先接單一 origin region。
- Create/redirect API。
- Azure SQL Database primary + distributed cache。
- Snowflake-like ID + Base62。
- 基本 idempotency 與 async click event。
- 不允許修改 destination。

### Scale-up version

- Process-local + regional cache。
- Event stream partitioning 與聚合。
- 驗證 Front Door 最忙 PoP、WAF 規則與入口切換風險。
- Partition/hot-key dashboard。
- Load/stress/soak benchmark。
- Negative caching 與 abuse protection。

### Production-ready global version

- Multi-region service deployment。
- Database replication/consistency benchmark。
- 明確 global visibility SLO。
- Automated failover/failback runbook。
- Chaos、RPO/RTO、capacity test。
- Privacy、audit、reconciliation。
- Error budget、on-call alerts、cost/headroom policy。

### Future extensions

Custom aliases/domains、QR code、tiered analytics、safe browsing、tenant-specific domains/quotas，以及能證明 cache invalidation SLA 後再導入的 editable links。

## 15. Interview Summary

> 每天建立 50 萬筆、轉址 5,000 萬次，五年約 9.125 億筆。10 倍尖峰含額外預算約 6,845 RPS。即使流量集中到同一 PoP，單一 Front Door profile 在公開限制內仍有餘裕。P99 < 50 ms 與可用性 99.99% 待實測。
>
> Create 在單一 SQL 交易中保護請求鍵與短碼，提交後才回 201。Redirect 經 Front Door 到區域服務，使用 local cache、Redis 與 SQL 主鍵查詢。每次跳轉檢查狀態及期限。
>
> 入口不快取可撤銷的 302，讓 origin 觀察成功轉址並非同步發送統計事件。代價是區域服務要承接完整流量，且需量測送出事件前故障造成的漏計。
>
> 若跨區 miss 拖累尾延遲，先比較 SQL 讀副本與 Cosmos DB 讀取模型。只有在冪等、撤銷與復原測試通過，且完整成本合理時才增加第二種資料庫。
>
> 最大風險是 cache/replica stale state，尤其停用或修改 destination 時的 stale-positive。驗證時要分開量 DB request latency 與 `write ack -> another-region first visible`，用 step-load 找 Maximum Sustainable Throughput，再做 region/DB failover、queue outage 與 clock rollback chaos test，實測 RPO/RTO、tail latency 與重複/遺失。

## Validation Status

- [x] Problem、requirements、API、data model。
- [x] Architecture、core flows、cache、ID、analytics decoupling。
- [x] Failure modes、consistency reasoning、security、benchmark methodology。
- [ ] 真實 peak factor 與資料尺寸。
- [ ] Cosmos consistency vs SQL Geo Replica benchmark。
- [ ] Cache hit ratio/working set simulation。
- [ ] RPO/RTO 與 global visibility SLA。
- [ ] Cost model。
- [ ] 單一 profile 集中流量、入口設定回復、備份還原與同鍵並行測試。
