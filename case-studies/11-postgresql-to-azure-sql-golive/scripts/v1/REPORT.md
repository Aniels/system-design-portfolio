# PostgreSQL → Azure SQL Database 實際 go-live 演練報告

**結果：PASS。** 本文數據由原始 JSONL 與 result.json 產生；未取得證據的項目不宣稱成功。

## 結論與信心

- 實際斷言：20/20 通過。
- 信心：對這次合成資料與已測情境為高；對真實 production 工作負載的適用性尚未驗證。
- 這是本機 Docker 模擬地端，連到真實 Azure SQL Database 的跨引擎遷移演練。
- 實測的是 WAL 近即時增量同步；初始複製在 writers 啟動之前完成。

## 已查證事實

| 項目 | 實際資料 |
|---|---|
| 訂閱 | `<SUBSCRIPTION_ID>` |
| 資源群組 | `<LAB_RESOURCE_GROUP>` |
| Azure SQL | `<SQL_SERVER>.database.windows.net` / `golive_lab` |
| 規格 | East Asia；Basic 5 DTU；2 GB；Entra-only；TLS |
| 來源 | 本機 PostgreSQL 17.12 Docker；loopback 55432 |
| 執行起點（UTC） | 2026-12-28T10:34:22.303012+00:00 |
| 完成（UTC） | 2026-12-28T10:36:38.393992+00:00 |
| 長交易實際持續 | 120.177 秒 |
| 停新寫入至目標業務寫入驗證 | 103.754 秒 |
| 短交易 | 30 筆 |
| 重送跳過 | 1 個交易 |
| 目標 ledger | 35 個來源 commit |

時間說明：UTC 加 8 小時可換為臺灣時間。維護時間包括長交易排空、資料驗證、重新連線與應用寫入；不是 Azure 平台的 SLA，也不是純 CDC 延遲。

## 核心情境的實測結果

| 情境 | 證據／結果 |
|---|---|
| 長交易已啟動 | PASS；`{}` |
| drain 階段拒絕新寫入 | PASS；`{"sqlstate": "P0001"}` |
| 長交易存在時 NO-GO | PASS；`{"active_transactions": [[115, "lab-long-transfer", "idle in transaction", 40.920256]], "decision": "NO_GO"}` |
| 未提交長交易沒有部分可見結果 | PASS；`{"source": [[1, 100000], [2, 100000]], "target": [[1, 100000], [2, 100000]]}` |
| 長交易期間短交易仍同步 | PASS；`{"target_short_transactions": 30}` |
| 來源應用交易排空 | PASS；`{"active": []}` |
| 目標收到切換 barrier | PASS；`{}` |
| 不確定 ACK 的交易重送去重 | PASS；`{"duplicates_skipped": 1}` |
| accounts 全量相同 | PASS；`{"source_rows": 115, "target_rows": 115, "source_sum": 10000105, "target_sum": 10000105, "source_sha256": "fdbb86a3fc59043d6164136918638f14000f939dcbf58ac7c9711dc7f812b570", "target_sha256": "fdbb86a3fc59043d6164136918638f14000f939dcbf58ac7c9711dc7f812b570"}` |
| journal 全量相同 | PASS；`{"source_rows": 32, "target_rows": 32, "source_sum": 730, "target_sum": 730, "source_sha256": "a696a99ed47b613955332d73ea24b2716ee4e89d1b5a78807b78aab1f5275647", "target_sha256": "a696a99ed47b613955332d73ea24b2716ee4e89d1b5a78807b78aab1f5275647"}` |
| 長交易提交後完整套用 | PASS；`{"rows": [[1, 99300], [2, 100700]]}` |
| rollback 與拒絕的寫入沒有搬到目標 | PASS；`{}` |
| 切換後來源 app 無寫入權限 | PASS；`{"sqlstate": "42501"}` |
| 獨立應用程序使用切換後連線 | PASS；`{}` |
| Azure SQL 業務轉帳成功 | PASS；`{"rows": [[3, 99995], [4, 100005]]}` |
| 新交易只存在目標 | PASS；`{}` |

## 切換前資料驗證

| 表 | 來源／目標筆數 | 來源／目標加總 | SHA-256 相同 |
|---|---|---|---|
| accounts | 115 / 115 | 10000105 / 10000105 | True |
| journal | 32 / 32 | 730 / 730 | True |

完整每列比對與 SHA-256 在 `evidence/cutover-comparison.json`。切換後目標接受新寫入，兩端資料開始有意分歧，因此不能拿切換前 checksum 當成切換後仍完全相同的證明。

## 同步延遲觀察

30 筆短交易中取得 30 個 source commit log → target commit log 樣本。中位數 16.686 秒、最大 25.526 秒。樣本包含一次故障重連、Basic 規格與單執行緒 consumer backlog。這是本機觀測的端到端時間近似值，並非通用效能保證。

## 重要時間線（UTC）

| 時間 | 相對秒數 | 事件 |
|---|---|---|
| 2026-12-28T10:34:22.303012+00:00 | 7.328 | environment_verified  |
| 2026-12-28T10:34:22.605153+00:00 | 7.63 | slot_created_before_initial_copy  |
| 2026-12-28T10:34:29.709498+00:00 | 14.734 | initial_copy_complete  |
| 2026-12-28T10:34:29.749445+00:00 | 14.774 | long_transaction_open  |
| 2026-12-28T10:34:34.174360+00:00 | 19.199 | fault_injected_after_target_commit_before_source_ack  |
| 2026-12-28T10:34:38.197465+00:00 | 23.222 | cdc_duplicate_skipped  |
| 2026-12-28T10:34:54.500121+00:00 | 39.525 | maintenance_started_new_source_writes_disabled  |
| 2026-12-28T10:35:10.927496+00:00 | 55.952 | assertion cutover_gate_rejects_active_long_transaction |
| 2026-12-28T10:36:29.926959+00:00 | 134.951 | long_transaction_committed  |
| 2026-12-28T10:36:30.244107+00:00 | 135.269 | source_fenced_and_barrier_committed  |
| 2026-12-28T10:36:32.493237+00:00 | 137.518 | application_route_switched_to_azure_sql  |
| 2026-12-28T10:36:38.111063+00:00 | 143.136 | application_process_result  |
| 2026-12-28T10:36:38.393992+00:00 | 143.418 | rehearsal_passed  |

## 推論與操作意義

- 本次長交易期間短交易可以同步，但切換仍須等待長交易提交；只看已送達的資料或 slot 位置不能證明來源已無未提交變更。
- 保留交易邊界與同交易 ledger 可以處理本次測試的 ACK 不確定重送；沒有測試多 consumer 競爭、來源 crash、目標 failover 或大型交易。
- 本次有明確維護窗口，不能稱為完全零停機。

## 建議與未驗證範圍

正式遷移前仍需做 schema 與 SQL 相容性分析、線上一致 snapshot、實際流量壓測、WAL 空間監控、Private Endpoint、最小權限、成熟 CDC 工具評估，以及 GO 後的反向資料復原演練。詳細差異、回復界線、重現與清理步驟見 [RUNBOOK.md](RUNBOOK.md)。

**GO 後不能直接切回來源：** 目標新增的 journal 1000000 未反向同步，直接切回會遺失這筆交易。

## 原始紀錄索引

- `evidence/timeline.jsonl`：所有事件、UTC、assertions、LSN、XID。
- `evidence/what-if.json`、`deployment.json`、`database.json`：實際 Azure 變更與設定。
- `evidence/initial-comparison.json`、`cutover-comparison.json`：初始及切換前全量驗證。
- `evidence/target-ledger.json`：目標提交清單。
- `evidence/result.json`、`latency.json`：機器可讀結果。
- `source.sql`、`target.sql`、`rehearse.py`、`app.py`：實際執行內容。
- `operations.md`：環境問題、處理過程；`requirements-lock.txt`：套件版本。

## 可放心轉貼的版本

本次已在獨立測試環境完成本機 PostgreSQL → Azure SQL Database 的 WAL 增量同步與 go-live 演練，結果 PASS。測試包含 120.177 秒長交易、30 筆短交易、交易 rollback、同步連線中斷重送及切換後應用寫入。長交易未提交時拒絕切換；排空來源交易、確認 barrier 到達並全量核對資料後才開放目標寫入。這是合成資料 lab，初始複製在寫入負載啟動前完成，尚不能代表 production 遷移驗證或零停機保證。

## 官方依據

- [Microsoft DMS 支援情境](https://learn.microsoft.com/azure/dms/resource-scenario-status)：未列出此跨引擎原生 online 路徑。
- [PostgreSQL logical decoding](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html)：交易變更、slot 與重送處理責任。
- [Microsoft Entra token authentication](https://learn.microsoft.com/sql/connect/python/mssql-python/entra-authentication)：token 連線模式。

## 收尾狀態

已於 2026-12-28T10:38:02.7749434Z 移除臨時 IP 防火牆規則並停止本機來源容器；兩端資料與證據保留。Azure SQL 資料庫仍會計費。
需重新查看時可執行 `reopen.ps1` 開放當前 IP 並啟動來源，再執行 `app.py read`。請勿重跑 single-use transfer 或 rehearse.py。
不再需要環境時，請使用 `cleanup.ps1`，核對群組名稱後刪除。
最終防火牆、Entra-only 與容器狀態分別在 `final-firewall-rules.json`、`entra-only.json`、`stopped-container.txt`。
