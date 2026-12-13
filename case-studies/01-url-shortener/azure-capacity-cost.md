# Azure 入口容量與成本：SQL-first 的共用條件、Cosmos 對照試算

**先讀 [SQL-first 主設計](README.md#6-high-level-architecture) 或 [面試展示](presentation.html)。** 本文的入口配額與命中率情境可用於兩種資料庫候選；下半部保留舊 Cosmos DB／Session 參考架構、規格與費用，不能當成 SQL 的容量或報價。原 Cosmos create RU 假設也未涵蓋經驗證的跨分區冪等復原流程。

## 資料庫選型不會改變入口的限制

**規模不變：**平均約 116,898 RPS，假設 redirect 與 create 同時達到 10× 尖峰，合計約 1,168,981 RPS。只算這兩種請求，平均就已高於 [單一 AFD profile 的公告基準](https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/azure-subscription-service-limits#azure-front-door-standard-and-premium-service-limits) 100,000 RPS；另有每 PoP／profile 15,000 RPS。提高配額需向 Azure 確認，不能當成已核准。Edge 命中省的是回源，仍計入入口請求。

**分流不是備援。** 若允許多個 hostname，`ceil(1,168,981 / (100,000 × 0.8)) = 15` 個 profiles 是 20% 餘裕下的均攤情境，不是驗證過的部署數。建立時只綁 `publicHost`，不綁 Azure 資源 ID；既有 hostname 不會隨新連結分流。Azure Front Door [不能把已驗證的同一 custom domain 同時加入另一個 profile](https://learn.microsoft.com/en-us/azure/frontdoor/standard-premium/how-to-add-custom-domain)。若要求保留原網址的入口容錯，可評估 [DNS 切換到不同 CDN 或具 WAF 的替代入口](https://learn.microsoft.com/en-us/azure/frontdoor/high-availability)，預先確認 TLS、Host 路由、回源與 DNS 收斂；不假設 origin failover 能處理入口失效，也不假設切換無中斷。

以下固定尖峰約 1,157,407 redirect RPS、11,574 create RPS，並假設 15 個 profiles 的兩類流量都均攤。Create 一律回源；若使用單一 `api.s.io`，需另外計算該 profile，再按 hostname × PoP 與 Private Link 區域叢集回放實際流量。

| 假設 Edge 命中率 | 全站轉址回源 | 每 profile 平均回源（含 create） | 與單一 Private Link 區域叢集比較 |
|---|---:|---:|---|
| 95% | 約 57,870 RPS | 約 4,630 RPS | 均攤且全落一叢集仍低於 7,200，尚需驗證偏斜 |
| 90% | 約 115,741 RPS | 約 8,488 RPS | 全落一叢集會超額 |
| 0% | 約 1,157,407 RPS | 約 77,932 RPS | 即使均攤到三個叢集也會超額 |

[Private Link 的 7,200 RPS 限額](https://learn.microsoft.com/en-us/azure/frontdoor/private-link#frequently-asked-questions)以每個 profile、每個 AFD 區域叢集計算，不是整個 profile 的全域限制。95% 是假設；先測 `302`／`307` 是否能命中、到期／停用後是否會回舊值，以及 origin outage 的行為。Front Door 文件指出 [某些情況可能在快取到期後回應舊資料](https://learn.microsoft.com/en-us/azure/frontdoor/front-door-caching#cache-behavior-and-duration)，所以 TTL 不是不會回舊值的證明。必要時停用相關路徑的 Edge 快取，按降低後的命中率重算。沒有一個情境已證明 P99 < 50 ms 或 99.99%。

**SQL 費用待驗：**以 [資料庫選型](database-selection.md#6-驗證與決策門檻)量出的 table/index bytes、冪等保存量和可持續 commit/log/redo 吞吐選擇 tier／分片；再計 geo replicas、備份、網路與入口。比較 Cosmos 時固定相同交易保證、流量與 SLO，不移植 Cosmos RU 或每筆儲存假設。

## Azure 架構圖（Cosmos 對照情境）

舊三區情境：累積五年資料的可試算項目約 **USD 532,000／月**，不含未報價的 AFD 請求費。用公開首級請求單價外推約 **USD 997,000／月**，不是 Azure 報價或 SQL 預算。

```mermaid
flowchart TB
    U["瀏覽器與 API 客戶端"]
    DNS["Azure DNS：15 個公開 hostname<br/>s01.s.io … s15.s.io"]
    AFD["15 × Azure Front Door Premium<br/>每個 hostname 直達一個 profile<br/>WAF、TLS、Edge cache"]
    HIT["允許快取的 302 / 307 直接回應"]

    subgraph APP["三區：East US 2、West Europe、Japan East"]
        direction TB
        ACA["Azure Container Apps Dedicated<br/>每區一個 zone-redundant environment"]
        R["Redirect Service：L1、本區讀取"]
        C["Create Service：冪等、配 hostname、發號"]
        S["Stats API"]
        L2["每區 Azure Managed Redis B50 HA"]
        ACA --> R
        ACA --> C
        ACA --> S
        R -->|"L1 miss"| L2
    end

    DB["Azure Cosmos DB for NoSQL<br/>三區副本、單寫入區、Session consistency"]
    AGG["Azure Cosmos DB：批次聚合結果"]
    EH["Azure Event Hubs Dedicated<br/>三區各一組；每組接五個 AFD profiles"]
    W["每區 ACA 批次聚合 worker<br/>去重、篩選成功 redirect"]
    B["Azure Blob Storage ZRS<br/>去識別化事件封存"]
    MON["Azure Monitor：指標、告警、取樣應用日誌"]

    U -.->|"DNS 解析"| DNS
    DNS -.->|"回傳對應 AFD 的地址"| U
    U -->|"HTTPS 直連"| AFD
    AFD -->|"Edge hit"| HIT
    AFD -->|"Edge miss 或 API：Private Link"| ACA
    L2 -->|"miss 時由 Redirect Service point read"| DB
    C -->|"條件式寫入；保存原 publicHost"| DB
    S --> AGG
    AFD -.->|"Access Log：含 Edge hit 和 miss"| EH
    EH --> W
    W --> AGG
    W --> B
    AFD -.-> MON
    ACA -.-> MON
    DB -.-> MON
```

此圖只代表原三區、多 hostname 候選，沒有替既有 `s.io` 設計替代入口。三區可以接同一 profile 的回源流量。統計以 Edge Access Log 為來源，不再把同一次 origin 事件加進去。Azure Monitor [資源日誌不是無損事件流](https://learn.microsoft.com/en-us/azure/azure-monitor/platform/resource-logs)；若要求每一點擊都可稽核，這條統計路徑不夠。

## 資源規格試算（Cosmos 對照）

以 [專案流量](README.md#3-scale-estimation)為準：每天 **100 億次 redirect、1 億次 create**，每月分別約 3,000 億與 30 億次。採用 30 天流量、730 小時月牌價。設計尖峰先用平均的 **10 倍**（待驗證）：**1,157,407 redirect RPS + 11,574 create RPS ≈ 1,168,981 RPS**，不含未知的 Stats API 和額外 WAF 攻擊流量。試算假設各 profile 平均分流、最忙 PoP 承接總尖峰 10%、計費區域為北美／歐洲／亞太（含日本）50%／30%／20%；這些不是實測值。Create 客戶端也需事先分配 API 入口，例如依租戶配置 `sNN.s.io/v1/urls`；這與回傳短鏈的 hostname 是兩個決策。若所有 create 都走固定 `api.s.io`，該 profile 的入口和 Private Link 流量不能平均分攤，必須單獨重算。

| 元件 | 試算規格與推導 | 尚待驗證 |
|---|---|---|
| [AFD Premium](https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/azure-subscription-service-limits#azure-front-door-standard-and-premium-service-limits) | 15 個 profile 均攤約 77,932 RPS／profile。若最忙 PoP 接 10%，約 7,793 RPS／profile，低於保留餘裕後的 12,000 設計值。以 600 B／回應，總尖峰 edge egress 約 5.61 Gbps。 | 單一熱門短鏈不能均攤；需按 hostname × PoP 重播流量。15 組 profile 不提供同 hostname 備援。 |
| [AFD Private Link](https://learn.microsoft.com/en-us/azure/frontdoor/private-link) + [ACA Dedicated D8](https://learn.microsoft.com/en-us/azure/container-apps/workload-profiles-overview) | 假設 **95% redirect Edge hit**，全站尖峰約 57,870 redirect RPS 回源，加上 11,574 create RPS；均攤約 4,630 回源 RPS／profile。每區先以 **62 台 D8**（8 vCPU／32 GiB）試算：18 redirect（2,000 RPS／台，承接全站 redirect 回源的 60%）、24 create（500 RPS／台，任一候補寫入區可承接全部 create）、20 worker（20,000 log records/s／台）。 | **7,200 RPS／profile／Private Link 區域叢集**是獨立上限。台數是待測吞吐換算，不是 Azure 保證；需驗證 ACA/訂閱 quota、Stats API 餘裕、區域流量偏斜及故障切換。 |
| [Azure Managed Redis B50 HA](https://learn.microsoft.com/en-us/azure/redis/plan-tiers-and-capacity) | 每區一個 HA instance。假設每區熱資料 2,000 萬筆 × 1 KB（含 Redis 開銷）約 20 GB；L1 + Redis 合計命中率暫取 90%（以回源 redirect 為分母）。若單區承接 60% 回源，即使 L1 無命中，Redis 也需承接約 34,722 次／秒的讀取，再加回填流量。 | 用真實 key/value 和 TLS 量測記憶體、P99、eviction 與 hot key；記憶體夠不等於吞吐夠。 |
| [Cosmos DB for NoSQL](https://learn.microsoft.com/en-us/azure/cosmos-db/concepts-limits) | Metadata + 冪等資料每區共用 **250,000 manual RU/s**；聚合資料另抓 **10,000 RU/s + 2,000 GB／區**。單寫入區壓力保守按全部 DB 讀取計：`11,574 × 11 RU/create + 57,870 × 10% × 1 RU/read ≈ 133,102 RU/s`。五年 mapping 含索引估 `1,825 億 × 1.2 KB = 219,000 GB／區`，再加 7 天冪等資料 `7 億 × 400 B = 280 GB／區`。容量本身把 manual RU 下限推至約 219,280 RU/s，50 GB／physical partition 推算至少約 4,386 個 partition。 | 用 `RequestCharge` 確認 RU、文件與索引大小、TTL 清理及複寫流量；量測冷快取、熱分割區、寫入區切換和新短鏈跨區可見性。聚合 RU 僅為預算假設，需實測批次合併比。 |
| [Event Hubs Dedicated](https://learn.microsoft.com/en-us/azure/event-hubs/event-hubs-dedicated-overview) + Blob | 每筆輸出日誌先抓 1 KB，尖峰約 1,169 MB/s；五個 profile 對應一組，均攤約 **390 MB/s／組**。三組各 **5 CU**，以 100 MB/s／CU 的文件參考值再保留 20%，起始 400 MB/s／組。每組先用 128 partitions；24 小時持續尖峰約 33.7 TB／組，低於 5 CU 含的 50 TB。處理後以 250 B／筆估 Blob ZRS 保留 7 天約 17.7 TB（全站）。 | 390 MB/s 已接近設計值；確認等級地區供應、zone-redundant cluster 支援申請、日誌大小、批次分布、consumer lag 及突波。 |

## 每月費用（USD，Cosmos 對照）

2026-12-13 公開 PAYG 牌價；區域費率用 [Azure Retail Prices API](https://learn.microsoft.com/en-us/rest/api/cost-management/retail-prices/azure-retail-prices) 查核。下列費率若列三個數字，順序皆為 **East US 2／West Europe／Japan East**。流量用十進位 GB。按候選規格整月開啟、五年資料存量估算，不是首月或自動縮容後的費用。

| 項目 | 可重算的月費公式 | USD／月 |
|---|---|---:|
| [AFD Premium](https://azure.microsoft.com/en-us/pricing/details/frontdoor/) 基礎費＋傳輸 | `15 × $330`；edge → client 共 181,800 GB，用公開首級加權 `$0.0894/GB` 作保守試算；edge → origin 共 10,800 GB（5% redirect + 全部 create × 600 B），加權 `$0.028/GB`。 | 21,505 |
| [ACA Dedicated](https://azure.microsoft.com/en-us/pricing/details/container-apps/) | `62 × 730 × 各區 (8 × vCPU 時價 + 32 × GiB 時價) 加總`。vCPU：`0.057077 / 0.080859 / 0.057077`；GiB：`0.004978 / 0.006638 / 0.004978`。另以 `$0.20/hr/區` 計環境 Dedicated 與 ACA private endpoint 管理費。 | 95,082 |
| [Managed Redis B50 HA](https://azure.microsoft.com/en-us/pricing/details/managed-redis/) | `2 nodes × 730 × ($1.257 + $1.496 + $1.609)`。 | 6,369 |
| [Cosmos DB](https://azure.microsoft.com/en-us/pricing/details/cosmos-db/standard-provisioned/) RU + storage | 每區 `260,000 RU/s ÷ 100 × 730 × 區域時價 $0.008 / $0.008 / $0.009 × 1.25`（單寫入、manual、zone redundant）；另計每區 `221,280 GB × $0.25 / $0.25 / $0.2825`。 | 232,464 |
| Event Hubs Dedicated | `5 CU × 730 × ($6.849 + $6.849 + $8.576)`；24 小時保留在內含容量假設內。 | 81,300 |
| [Azure Monitor：Access Log 匯出](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/supported-logs/microsoft-cdn-profiles-logs) | 3,030 億請求 × 1 KB = 303,000 GB。`303,000 ÷ 3 × ($0.25 + $0.325 + $0.362)`，以接收區牌價作計費代理；全球來源的實際 meter 地區待確認。 | 94,637 |
| Blob 封存 | 17,675 GB 均攤三區 Hot ZRS（`$0.023 / $0.024 / $0.025`）；假設每 64 MB 一次寫入，約 118 萬次／月，`$0.081 / $0.088 / $0.081` 每萬次。 | 434 |
| **可試算小計（不含 AFD 請求費）** | 用未四捨五入的項目相加。 | **531,791** |
| **AFD 請求費：只作量級外推** | 公開表每計費區首 2.5 億次有牌價，超過請洽 Microsoft。若將首級北美／歐洲 `$0.015`、亞太 `$0.0168` 每 10,000 次套用到全部流量：`3,030 億 ÷ 10,000 × $0.01536`。Edge hit 也計費。 | **465,408（非報價）** |
| **合計：公開首級單價外推的參考值** | 實際預算為可試算小計加上 AFD 請求報價，再加未計項目。 | **997,199（非報價）** |

- 實際高量 AFD 傳輸／請求合約價、超出模型的 Stats API／攻擊流量、無中斷備援入口、Cosmos 跨區複寫網路、額外備份與復原、Azure DNS、容器映像、資料層 Private Endpoints／網路及取樣監控儲存未納入。Blob 只估上述容量與寫入；不含額外查詢、讀取與長期保存。
- 報價優先確認三件事：AFD 每萬次的加權報價每差 **USD 0.001**，月費差 **USD 30,300**；平均日誌每多 **100 B**，匯出費按模型多 **約 USD 9,464／月**，Event Hubs 也須重算；metadata 每筆含索引多 **200 B**，五年存量下僅儲存就多 **約 USD 28,561／月**，還可能推高 RU 下限。
