# PostgreSQL → Azure SQL go-live 演練操作手冊

## 目的與架構

```mermaid
flowchart LR
  App[本機合成應用] --> PG[Docker PostgreSQL 17]
  PG --> WAL[WAL / test_decoding slot]
  WAL --> CDC[Python CDC 單一消費者]
  CDC --> SQL[Azure SQL Database Basic]
  Route[app-route.json 切換] --> NewApp[獨立應用程序]
  NewApp --> SQL
```

這是實際跨引擎 lab。Docker 是地端模擬環境，並非連到使用者既有的 production PostgreSQL。使用者明確選擇 Azure SQL Database；未使用 Azure Database for PostgreSQL。官方 DMS 支援矩陣未列出這個 source/target 的原生 online 遷移，因此使用範圍有限的自製 WAL consumer 驗證 cutover 邏輯。

## 安全與資源

- 所有 Azure 變更限制於 `<LAB_RESOURCE_GROUP>`。實際 server 名稱在 `config.json`。
- Basic、5 DTU、2 GB 是本次設定；費用以 Azure 帳單為準，此文件不提供未查證的價格。
- Entra-only；本機 CLI 使用既有登入操作；不寫入 access token。
- SQL 連線 TLS 並驗證憑證。只開目前出口 IP，不允許 `0.0.0.0` Azure 全域例外。
- PostgreSQL 容器採 trust，只綁定 loopback 55432。這僅適用隔離合成 lab；本機其他使用者也可能存取，production 必須使用 SCRAM、TLS、最小權限、受控網路。
- 目標使用操作者 Entra administrator 身分，供本次演練；production 應分離 CDC 與應用身分，不使用管理員做應用寫入。
- 資源建立使用 ARM template；what-if 成功且僅 Create/NoChange/Ignore 才建立。

## 重現步驟

本次環境是 single-use。不要在保留的資料庫上直接重跑並覆寫證據。新一輪應使用新的資源群組、server、container、slot 與 evidence 目錄。

1. `python -m venv .venv`；安裝 `requirements-lock.txt` 中的版本；確認 ODBC Driver 17 或修改為已安裝的版本。
2. Azure CLI 登入指定 tenant，確認 subscription；必要時 `az login`。不得把 token 貼入報告。
3. 啟動 Docker Desktop；參考 `operations.md` 的容器建立命令，只用測試資料。
4. 執行 `provision.ps1`；先檢查 `evidence/what-if.json`，再查看 `evidence/deployment.json`。
5. 執行 `.venv\Scripts\python rehearse.py`；日誌會即時寫入 `evidence/timeline.jsonl`，失敗會回傳非零狀態。
6. 檢查 `evidence/result.json` 的 PASS、所有 assertion 與完整 cutover comparison。
7. `app.py read` 會讀取目前路由並建立真實連線；`app.py transfer` 是 single-use probe，不可重跑相同 journal ID。

## 演練階段與 go/no-go

| 階段 | 動作 | 證據／門檻 |
|---|---|---|
| 初始複製 | writers 尚未啟動，先建立 slot，再複製 100 筆 accounts | initial-comparison.json 每列相同 |
| 持續同步 | 30 筆短交易；帳戶轉帳、插入、更新、刪除 | timeline source commit / target commit 與 journal_ids |
| rollback | journal 888888 插入後 rollback | 來源與目標皆無此筆 |
| 長交易 | accounts 1、2 轉帳 700；journal 900001；至少保持 120 秒 | pg_stat_activity、原始可見餘額、長交易 commit 時間 |
| drain | 短交易完畢後 admission=false；不接受新寫入 | journal 777777 被 trigger 拒絕 |
| NO-GO | 長交易仍開啟時，不准切換 | assertion 記錄 active transaction 與 decision=NO_GO |
| 重送 | 目標提交後、來源 ACK 前斷開兩端連線，再重新連線 | duplicate skipped，ledger 與資料同一目標交易 |
| final fence | 等來源工作負載排空；撤銷 app 寫入權限；取得表鎖；寫入 barrier | app active transaction=0；999999 commit |
| 追平 | 目標收到 barrier；全量比對 | accounts / journal 的每列、SHA-256、筆數與加總相同 |
| GO | 路由改 Azure SQL；獨立 app process 實際轉帳 | accounts 3、4 變更；journal 1000000 只在目標 |

## 交易正確性與故障模型

WAL consumer 用 peek 讀取完整交易，再以單一 Azure SQL transaction 套用該來源交易所有 changes 與 commit_lsn ledger。目標 commit 成功後才呼叫 get_changes 消費到該 LSN。若目標已提交但 ACK 不確定，重啟後以 ledger 跳過重複；如果目標未提交，rollback 後可重試。本次故障測試是「真實斷線並重建連線」，不是殺掉 OS process；不宣稱涵蓋所有 crash/power-loss 情境。

初始 snapshot 是在 writers 啟動前建立，沒有驗證高負載下 export snapshot 與 replication slot 邊界協調。正式線上遷移必須使用 snapshot/LSN 一致的工具；不可把這個簡化初始化當成一般 production 線上初始化流程。

`lag=0` 或 confirmed_flush_lsn 不是充分切換條件。長交易未提交時可能尚未有可套用的 changes，restart_lsn 也可能保持較舊位置。真正的門檻是寫入管制、舊交易排空、barrier、完整比對及應用驗證。

## 回復界線

- GO 之前：維持目標禁止業務寫入，若任一門檻失敗就保持來源為主；確認沒有目標獨有資料後，可重新授權來源、admission=true、恢復原應用。
- GO 之後：本次 journal 1000000 只存在 Azure SQL，來源已落後。沒有反向同步，直接切回會遺失此筆交易。
- 需要 GO 後 rollback 時：先停止目標寫入，保存並核對目標新增交易，依已測試的 reverse CDC／補償或重建流程處理，才能重新開放來源。這個 lab 未演練反向資料遷移。

## production-ready 差異與風險

| 本次 MVP | 正式遷移需增加 |
|---|---|
| 兩張 bigint 表，PK 不變 | 全 schema assessment、型別／collation／timezone／identity／JSON／NULL／精度轉換 |
| 自製 test_decoding parser | 成熟 CDC 工具、版本相容性、DDL 政策、交易排序、TOAST、大交易與多表一致性 |
| 單一 consumer，fail-fast | 持久 checkpoint、重連／backoff、backpressure、監控、重複／毒資料處理、HA |
| writers 靜止時 baseline | 一致 snapshot 與 WAL 邊界、並行初始載入、容量規劃 |
| 120 秒有限資料量 | 實際最長交易、WAL 空間上限、slot lag、壓力與故障復原演練 |
| trigger + 權限與表鎖 | 全部應用、ETL、排程、連線池、特權帳號一併管制；處理 prepared transactions |
| 本機 route file | 真實應用 driver／SQL 重寫、連線池重建、部署／DNS／feature flag、canary |
| 管理員 Entra 連線 | Managed Identity／最小權限的 CDC 與應用身分、Private Endpoint、稽核 |
| 小資料每列校驗 | 一致 cutover snapshot、分塊比對、業務不變量、效能與 query plan 驗證 |

## 收尾與清理

演練後先保存資料庫與證據供檢視，撤銷本次防火牆規則並停止本機容器。Azure SQL Basic 仍會計費，直到刪除資料庫或整個 lab 資源群組。`cleanup.ps1` 先顯示群組實際資源清單並要求輸入精確群組名稱；只操作本次 lab，不能用於既有其他資源。刪除前若仍需資料，先匯出。

## 官方參考

- [DMS 支援矩陣](https://learn.microsoft.com/azure/dms/resource-scenario-status)
- [PostgreSQL 17 logical decoding](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html)
- [test_decoding](https://www.postgresql.org/docs/17/test-decoding.html)
- [Logical decoding SQL functions](https://www.postgresql.org/docs/17/functions-admin.html#FUNCTIONS-REPLICATION)
- [Azure SQL Entra token authentication](https://learn.microsoft.com/sql/connect/python/mssql-python/entra-authentication)
