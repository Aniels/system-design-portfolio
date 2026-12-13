# ADR-0002: URL Metadata Consistency and Replication Baseline

- Status: Proposed
- Date: 2026-07-29
- Owners: Niels Chiu
- Updated: 2026-12-13

## Context

短網址 redirect 是全球、極端 read-heavy workload。題目要求 redirect P99 < 50 ms 與 99.99% availability，但尚未定義 create 成功後全球可讀的最大延遲、RPO/RTO，以及 destination 是否可修改。

Cosmos DB single-write + Session consistency 與 SQL single-primary + geo replica 在 replication topology 上都可能是 primary-centric asynchronous replication。真正差異在資料模型、partitioning、consistency contract、操作能力與相同 SLO 下的成本，不應只依產品名稱決策。

新增考量：mapping 與冪等結果需要一起提交。原先以 `shortCode` 分區的 Cosmos 模型，無法直接把 owner/key 冪等紀錄納入同 partition transaction；開啟 Strong consistency 也不會擴大交易邊界。

## Decision Drivers

- Redirect local read latency。
- Global visibility lag。
- Uniqueness 與 idempotency correctness。
- 1,825 億筆五年 metadata 的 partition/scale model。
- Region failover 的 RPO/RTO。
- Cache miss 下的 sustainable throughput。
- 相同 SLO 下的成本與操作複雜度。

## Considered Options

1. Cosmos DB single-write + Session consistency。
2. Cosmos DB Strong consistency。
3. Cosmos DB multi-region write。
4. Azure SQL single-primary + geo replicas。
5. 其他 distributed key-value store。

## Decision

目前採用 **SQL-first benchmark baseline，而非最終產品／SKU 綁定**；取代先前 NoSQL/Session 優先的測試順序：

- Mapping 預設 immutable。
- 優先評估 SQL single-primary + regional read replicas；在同一 database transaction 內建立 mapping 與冪等結果。
- `shortCode` primary key 與 `(ownerId, idempotencyKey)` unique constraint 裁決併發；不以先查再寫保證唯一性。
- 同 key/同內容回原結果，不同內容回 `409`；不同請求建立同一 URL 預設允許，不採全站內容去重。
- Cosmos single-write + Session 保留為對照。Conditional create／partition-local ACID 不要求全球 Strong reads；比較的是 transaction boundary，不是 SQL 有無「強一致」標籤。
- 非寫入區先讀本區副本；只有查無資料或副本暫時不可用時，才依 timeout／流量預算有限度回查 primary。未確認不存在前不得建立 negative cache。
- 若要求建立成功後全球立即可讀，需改動讀取／發布協議，例如回查權威來源或在所需區域可見後才回應；也可比較提供全球 Strong reads 的資料庫方案。這不是替 Azure SQL geo-replica 切換一致性等級。
- SQL async geo replication 仍可能有 stale read 與 forced-failover data loss，本地 ACID 不代表全球立即可讀或 RPO=0。
- 五年 1,825 億筆資料的 SQL 容量、索引、log 與 sharding 為驗證門檻；跨 database 後不能沿用單庫全域 transaction／unique 保證。

完整流程、限制、比較矩陣與來源見 [URL 去重與資料庫選型](../case-studies/01-url-shortener/database-selection.md)。

## Consequences

### Positive

- 將低延遲 local read 與 global write visibility 分開量測。
- 利用 immutable mapping 避免 stale-positive 的 destination update 問題。
- 不把雲端元件標稱 SLA 直接當成 application SLA。
- 同庫交易消除 mapping／冪等紀錄部分提交，降低 pending workflow 與補償複雜度。

### Negative

- SQL geo replica 與 Cosmos Session 都不保證另一區新 client 立即讀到新資料。
- Authoritative fallback 增加跨 region latency 與 failure path。
- 最終 database selection 尚未完成。
- SQL 單庫容量未證明；sharding 可能重新引入跨 transaction boundary 的協調成本。

### Risks and Mitigations

- Stale negative：受預算限制的 primary fallback；只對權威端確認的 miss 做短期 negative cache，並驗證建立時清除負快取。
- Stale disabled state：一般連結靠短 TTL、tombstone/version、edge purge 限制收斂時間；要求立即停用的連結不可用 Edge 或其他正向快取回應，無法查證權威狀態時 fail closed。
- Region outage data loss：forced-failover test 實測 observed RPO。
- Cosmos 對照方案 hot partition：以 `shortCode` 高 cardinality partition，並監控 physical partition saturation。
- SQL sharding：先證明 mapping／冪等共置與穩定 routing，再承諾分片後的 correctness。
- Ambiguous commit：沿用相同 key 向 authority 解析結果，不因 timeout 換 key 重建。

## Validation

分開測量：

1. End-to-end request latency。
2. `writeAckAt -> firstVisibleAtInRegion` visibility lag。
3. Maximum Sustainable Throughput。
4. Equal-cost throughput。
5. Equal-SLO cost。
6. Forced failover 的 RPO/RTO。

Cosmos consistency matrix：Strong、Bounded Staleness、Session、Consistent Prefix、Eventual。

SQL Geo Replica：primary commit latency/TPS、secondary read latency/TPS、log hardening lag、redo queue/lag、application-visible lag。

另外驗證同 key 併發、不同 body、commit 前後 crash、response lost、冪等窗口清理，以及 failover 同時遺失 mapping／冪等紀錄時的保證邊界；SQL/NoSQL 都以相同 correctness contract 比較。

## Revisit Conditions

- 產品要求 create success 後全球立即可讀。
- Destination 必須可修改。
- SQL geo-replica 或 Cosmos Session 的跨區可見性超出產品目標。
- SQL 在所需資料量下無法達到容量、成本、log 或 replica SLO。
- NoSQL partition 模型能以更低總成本與復原複雜度滿足相同交易需求。
- Multi-write conflict model可被證明更簡單且可靠。
