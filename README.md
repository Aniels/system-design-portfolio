# Niels Chiu · Cloud architecture & distributed systems

I use small, runnable services to test architectural decisions. These two examples explore what happens when a response is lost, two writers compete, or a transaction fails halfway through.

[Run both services](services/README.md) · [HTTP tests](services/service.test.mjs) · [Deployment & recovery](services/OPERATIONS.md) · [Azure design](case-studies/01-url-shortener/README.md)

## 先跑兩個服務

Linux 或 macOS 使用 Node.js 24。示範會建立兩個隔離的暫存資料庫，結束後清除資料。

```sh
git clone https://github.com/Aniels/system-design-portfolio.git
cd system-design-portfolio/services
node --test
sh demo.sh
```

| 面試展示 | 可以實際驗證的行為 | 深入閱讀 |
|---|---|---|
| **短網址管理** · 8311 | 建立連結、重送、重新啟動、撤銷。比較重送的短碼與撤銷前後的 302／410。 | [操作與 API](services/README.md#短網址) · [SQL 選型](case-studies/01-url-shortener/database-selection.md) |
| **會員與庫存** · 8312 | 兩個程序從 100 箱中分別預留 80 與 60 箱，只允許一筆成功。模擬寫入事件失敗，檢查庫存能否回復。 | [操作與 API](services/README.md#會員與庫存) · [交易邊界](tradeoff-notes/registration-and-stock-reservation.md) |

## What the evidence covers

- **PostgreSQL → Azure SQL go-live** · [瓶頸分析與兩輪實測](case-studies/11-postgresql-to-azure-sql-golive/README.md) · [事件時間報告](case-studies/11-postgresql-to-azure-sql-golive/TIMELINE-REPORT.md) · [互動時間圖](case-studies/11-postgresql-to-azure-sql-golive/INTERACTIVE.md)：同Basic規格把逐交易SQL呼叫9→1；第二輪在線snapshot複製期間持續寫入，保留120秒長交易、ACK故障重送與全量切換驗證。穩態延遲中位數0.212s、P95 0.261s；初始化積壓另列，不作production容量保證。

- **單機服務** · [交易實作](services/store.mjs)使用 SQLite 本機磁碟。兩個服務各自管理資料和金鑰，提供管理畫面、API、備份與回滾流程。[上線前檢查](services/OPERATIONS.md)列出尚待實機驗收的部分。
- **Azure SQL 實驗** · [原始壓測紀錄](case-studies/01-url-shortener/poc/load-result.json)來自另一個單區 PoC。25、75、150 目標 RPS 的 P99 分別為 25.5、94.0、127.4 ms，只有第一段低於 50 ms。每段僅 30 秒，尚無法判定根因或最大容量。
- **全球系統設計** · [三分鐘離線簡報](case-studies/01-url-shortener/presentation.html)討論如何決定交易邊界、讀取快取和入口容量。全球效能與跨區復原仍待驗證。

## Reusable Notes

- [企業交易平台選型｜多花 336 萬元提高可用性，值得嗎？](tradeoff-notes/enterprise-transaction-platform-tco.md) — 以三年容量、維運人力及尖峰停機損失比較三種方案，附損益兩平試算與驗收條件。

- [兩個請求都通過檢查，誰能提交？從會員註冊到物資預留](tradeoff-notes/registration-and-stock-reservation.md) — 用三項可重跑的測試，檢查唯一性、超額預留與交易回滾。

- [Azure SQL 選型指南｜互動簡報](tradeoff-notes/azure-sql-selection.html) — 下載 HTML 後用瀏覽器開啟。從跨庫交易、OS 相依與流量尖峰判斷搬遷方案，附五個選型情境。

- [OpenTelemetry in Azure Observability: Roles, Data Flow, and Trade-offs](tradeoff-notes/opentelemetry-azure-observability.md)
- [Kafka vs RabbitMQ — Queue vs Log Is No Longer Enough](tradeoff-notes/kafka-vs-rabbitmq-workload-semantics.md)
- [Distributed Systems Testing Strategy — Invariants, Faults, Recovery](tradeoff-notes/distributed-systems-testing-invariants-faults-recovery.md)
- [Digital Sovereignty and Vendor Exit Strategy](tradeoff-notes/digital-sovereignty-and-vendor-exit-strategy.md)
- [Vendor Exitability Engineering — ETO, ERO, Data & Control Planes](tradeoff-notes/vendor-exitability-engineering.md)
- [Multi-level Cache and Consistency](tradeoff-notes/multi-level-cache-and-consistency.md)
- [APIM AI Gateway × Foundry Priority Processing](tradeoff-notes/apim-ai-gateway-priority-processing.md)
- [Azure Hosted Agent — Session + RAG](tradeoff-notes/azure-hosted-agent-session-rag.md)
- [Strong Consistency vs Idempotency in Notification Delivery](tradeoff-notes/strong-consistency-vs-idempotency-notifications.md)
- [Azure Public IP: Basic → Standard SKU Upgrade](tradeoff-notes/azure-public-ip-basic-to-standard-upgrade.md)

## Architecture Decisions

- [ADR-0001: URL Short Code Generation](adr/0001-url-short-code-generation.md)
- [ADR-0002: URL Metadata Consistency and Replication Baseline](adr/0002-url-metadata-consistency.md)

<details>
<summary>研究清單與後續規劃</summary>

## Portfolio Roadmap

| # | Case study | 核心能力 | 狀態 |
|---|---|---|---|
| 01 | [URL Shortener](case-studies/01-url-shortener/README.md) · [3 分鐘展示](case-studies/01-url-shortener/presentation.html) | 多層快取、SQL 冪等交易、Azure 入口容量與容錯 | [單區 PoC 已測](case-studies/01-url-shortener/presentation.html#evidence)；全球設計待驗證 |
| 02 | [Global Rate Limiter](case-studies/02-global-rate-limiter/README.md) | Distributed quota、lease、failure policy | In progress |
| 03 | [Notification System](case-studies/03-notification-system/README.md) | Event-driven、retry、idempotency | In progress |
| 04 | [Chat System](case-studies/04-chat-system/README.md) | WebSocket、ordering、presence | Planned |
| 05 | [Cloud Storage](case-studies/05-cloud-storage/README.md) | Chunking、sync、metadata | Planned |
| 06 | [Social Feed](case-studies/06-social-feed/README.md) | Fan-out、timeline、celebrity problem | Planned |
| 07 | [Video Streaming](case-studies/07-video-streaming/README.md) | CDN、transcoding、adaptive bitrate | Planned |
| 08 | [Ride-hailing](case-studies/08-ride-hailing/README.md) | Geospatial index、matching、realtime | Planned |
| 09 | [Distributed Job Scheduler](case-studies/09-distributed-job-scheduler/README.md) | Lease、leader election、execution semantics | Planned |
| 10 | [Global Load Balancer](case-studies/10-global-load-balancer/README.md) | Anycast、DNS、health probe、failover | In progress |
| 11 | [PostgreSQL → Azure SQL go-live](case-studies/11-postgresql-to-azure-sql-golive/README.md) | 一致snapshot、WAL CDC、交易邊界、切換門檻與瓶頸實測 | 兩輪合成lab已測；production待驗證 |

> URL Shortener 的 SQL-first 是優先驗證的設計，不是部署成果。Azure 入口配額與切換、SQL 容量與分片、跨區可見性／RPO／RTO，以及相同 SLO 下的成本，都是尚未通過的上線門檻。既有 Cosmos 試算只作比較，不是 SQL 方案報價。

## Definition of Done

每個 case study 至少應包含：

1. 問題定義、功能與非功能需求
2. 明確的規模假設與容量估算
3. API、資料模型及 partition key
4. High-level architecture 與關鍵資料流
5. 一致性、可用性、延遲與成本取捨
6. Failure modes、重試、冪等與災難復原
7. Security、privacy、observability 與測試方法
8. Bottleneck、替代方案與演進路線
9. 五分鐘面試講解版

</details>

## Author

Niels Chiu — System design、distributed systems、Azure architecture and GenAI infrastructure.
