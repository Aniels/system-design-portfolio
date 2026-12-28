# 重現與操作

## 讀取結果

第二輪保持第一輪的 Azure SQL Basic 5 DTU。使用新的來源 DB 與目標 schema，第一輪資料與失敗嘗試保留。此次最終成功名稱：`golive_v2c`、`r2c`。本地完整操作時間線使用 UTC 與 monotonic 時間；GitHub 版本去除環境識別資料，但不改動效能與驗證數據。

## 前提與部署

- Python 3.13、Docker Desktop、Azure CLI 已登入具有 Azure SQL 存取權的 Entra 身分。
- Microsoft ODBC Driver 17 for SQL Server；套件版本在 requirements-lock.txt。
- 已建立支援 Entra-only 的 Azure SQL Database，操作者有建立獨立 schema 的權限。來源是隔離 PostgreSQL 17、`wal_level=logical`。
- 本次目標使用操作者管理員身分、來源 loopback trust，只適用合成 lab。正式上線應使用最小權限、SCRAM/TLS與受控網路。
- 未建立新 Azure 資料庫、未升級規格。若建立新資源，可參考 scripts/v1/infra/main.json，先 what-if，確認資源範圍；自行填入環境參數。不得直接重用公開範例中的識別值。

## 一次性操作（PowerShell）

以下在全新、可拋棄的lab環境中執行。`rehearse.py` 會建立新來源DB與角色、新目標schema；遇到同名既有資料會失敗，不會自動drop/reset。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-lock.txt

# 僅供隔離本機合成資料；正式環境不得使用 trust。
docker run -d --name pg-golive-lab `
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=golive `
  -p 127.0.0.1:55432:5432 postgres:17 `
  -c wal_level=logical -c max_replication_slots=4 -c max_wal_senders=4

$env:LAB_SQL_SERVER='<your-logical-server-without-domain>'
$env:LAB_SQL_DATABASE='<your-lab-database>'
$env:LAB_PG_PORT='55432'
$env:LAB_PG_DATABASE='golive_fresh_run'
$env:LAB_SQL_SCHEMA='fresh_run'

# 必須讓目前出口IP可連Azure SQL，並完成az login。
# 使用原始本機目錄時：python路徑為 ../pg-azsql-golive/.venv/Scripts/python。
Set-Location scripts/v2
..\..\.venv\Scripts\python benchmark.py
..\..\.venv\Scripts\python rehearse.py
```

benchmark一次會建立獨立`dbo.v2_bench`及ledger表；重跑應改名或使用新lab database，而不是清除原始證據。成功與失敗證據會在`evidence`產生。腳本fail-fast，沒有實作任意網路故障的自動復原；特定ACK故障演練會真實重建連線。

GitHub的`build_report.py`是這次紀錄整理工具，不是必要的遷移元件。它預期第一輪結果在相鄰原始目錄；公開README已保留本次生成結果。新實驗可依新的目錄調整報告輸入，不能把本次數字當作重跑結果。

## 正確性門檻

1. writer在slot建立前持續提交；slot建立時匯出snapshot。
2. 同snapshot transaction讀兩張表，複製到目標；複製中來源可新增、改寫、刪除。
3. CDC尚未開始前，目標逐列等於exported snapshot，證明沒有跨時間拼接baseline。
4. 載入期間保留WAL，copy結束後才重播slot。這個lab不實作baseline載入與CDC同時向相同目標表寫入。
5. 維持至少120秒長交易，其間已提交短交易可同步。未提交時不許切換，不允許看到半筆轉帳。
6. 提交後排空來源、撤銷應用權限、取得表鎖、寫入barrier。
7. 目標收到barrier，全量逐列、筆數、金額總和、SHA-256一致後，才切換。
8. 獨立app程序讀取route並連Azure SQL執行真實業務轉帳。

## 如何讀延遲

- `benchmark.json`：ABBA控制實驗，16筆serial、16筆batch、12個SELECT1樣本。每個serial細分stage，沒有把連線／token登入計入單筆套用時間。
- `latency.json`：所有post-snapshot交易及initial_copy/catchup/steady/drain分組。初始化積壓與故障重連都留在all樣本。
- `cdc-timing.json`：peek、單RPC與batch size；`timeline.jsonl`另有來源ACK時間。
- `resource-stats.json`與benchmark內DMV資料：15秒平均採樣，僅供判斷是否有持續資源壓力，不能證明沒有瞬間尖峰。
- `result.json`：只有所有門檻通過才PASS。`failed-attempt-*`不是成功實測的一部分，也未被刪除。

## 故障與回復界線

- 目標每筆來源交易自己BEGIN/COMMIT。多交易放在同RPC不等於整批原子提交；後面失敗可能已有前面commit。ledger允許從上次ACK安全重送。
- 這次故障是目標commit後，來源ACK前斷線與重建連線，沒有模擬作業系統斷電或DB failover。
- copy失敗沒有可恢復bootstrap checkpoint。保留失敗環境與log，修正後使用全新DB/schema/evidence重跑。
- GO前可維持來源為主，修復後重試；GO後目標已有獨有新資料，沒有reverse CDC時不能直接切回。
- 除app以外的特權使用者、ETL與排程也必須管制。此lab只驗證合成app角色的寫入fence，沒有宣稱能阻擋DB owner。

## 收尾與成本

本次已撤銷臨時IP防火牆規則並停止來源容器；Azure SQL保留、繼續計費。原始本機目錄提供closeout.ps1與cleanup.ps1，先檢視群組範圍及保存資料再刪除；GitHub不附帶可直接套用到私人訂閱的參數。

需要再次連線檢視時，只允許自己的當前IP並啟動容器。`app.py`含single-use journal ID，請勿直接重跑寫入；可用SELECT查詢保留資料。

## 五分鐘講解版

1. 第一輪是consumer能力低於producer，每筆交易多次跨網路呼叫，並非長交易鎖住所有同步。
2. 同SKU控制實驗把呼叫9→1，證明優先優化資料存取層比直接升級SKU更有根據。
3. 線上初始化的難點是snapshot與WAL邊界，不是單純bulk insert；用slot匯出的snapshot保證沒有缺口。
4. 保留每筆交易與ledger原子性，ACK不確定可去重，批次不應犧牲正確性。
5. Go-live不能只看lag=0，必須停止新寫入、排空長交易、確認barrier、全量核對並驗證新應用寫入。
