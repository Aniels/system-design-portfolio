# PostgreSQL → Azure SQL Database go-live 實際演練

狀態：實際演練 PASS（2026-12-28）。使用者已要求於指定訂閱實作，已確認目標是 Azure SQL Database。實際結果與限制見 REPORT.md。

## 範圍
- 訂閱：<SUBSCRIPTION_ID>。
- 全新資源群組 <LAB_RESOURCE_GROUP>；East Asia；Azure SQL Basic 5 DTU / 2 GB。不修改現有資源。
- 本機 Docker PostgreSQL 17，僅綁定 127.0.0.1:55432，模擬地端；合成資料。
- Azure SQL 使用 Entra-only，TLS，僅允許目前出口 IP。
- WAL test_decoding + Python 單一消費者；來源交易整批提交到目標，LSN ledger 和資料同一交易。
- 初始複製在寫入工作負載啟動前執行，slot 先建立；此 lab 不宣稱已驗證有負載的線上 snapshot。

## 驗收
1. 初始資料複製與持續 INSERT / UPDATE / DELETE。
2. 120 秒長交易；期間其他短交易持續提交並同步。
3. 長交易未提交，來源與目標皆看不到部分結果，cutover gate 拒絕切換。
4. 模擬目標提交後來源尚未 ACK 的中斷；重啟同步不重複套用。
5. 停止接受新的來源寫入，既有交易排空；寫入 barrier，確認目標已收到。
6. 每列全量 SHA-256（資料完整性校驗）、筆數、金額總和相同，才切換。
7. 來源應用帳號失去寫入能力；應用路由改為 Azure SQL，成功寫入。
8. 保留 UTC JSONL、SQL、腳本、環境版本、失敗與修正紀錄、驗證報告及清理方式。

## 風險與界線
- 近即時非零延遲。自製 decoder 僅支援 lab schema，不是通用遷移產品。
- 不搬移 stored procedures、DDL、permissions、extension 或任意 PostgreSQL 型別。
- 長交易影響切換時間與 WAL 保留；不可只看 lag=0。
- Azure SQL 開放寫入後，無反向同步時不能直接切回來源。
- 資源會產生費用；不假造即時定價。演練後撤銷防火牆、停止容器，Azure SQL 保留供檢視並提供清理命令。

## 已觀察
- Azure MCP 可讀取指定訂閱資源群組；CLI 顯示 Enabled。
- Docker 最初未啟動，已啟動後版本 28.0.4。
- CLI 在 sandbox 無法寫入既有 az.sess；提升權限後 account show 成功。
- 官方 DMS 支援矩陣未列出 PostgreSQL → Azure SQL Database 原生 online 路徑。

## 官方依據
- https://learn.microsoft.com/azure/dms/resource-scenario-status
- https://www.postgresql.org/docs/17/logicaldecoding-explanation.html
- https://www.postgresql.org/docs/17/test-decoding.html
- https://learn.microsoft.com/sql/connect/python/mssql-python/entra-authentication
