"""Render a readable report from measured events, never synthetic results."""
import json
import pathlib
from datetime import datetime
from statistics import median

root = pathlib.Path(__file__).resolve().parent
evidence = root/'evidence'
events = [json.loads(x) for x in (evidence/'timeline.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()]
result_path = evidence/'result.json'
result = json.loads(result_path.read_text()) if result_path.exists() else {'status':'INCOMPLETE'}
cfg = json.loads((root/'config.json').read_text(encoding='utf-8-sig'))
assertions = [x for x in events if x['event']=='assertion']
def first(name):
    return next((x for x in events if x['event']==name),None)
def stamp(item):
    return item['utc'] if item else '未確認'
commits = {1000+x['index']:x for x in events if x['event']=='short_transaction_committed'}
latencies = []
for event in events:
    if event['event']=='cdc_target_committed':
        for ident in event.get('journal_ids',[]):
            if ident in commits:
                latencies.append((datetime.fromisoformat(event['utc'])-datetime.fromisoformat(commits[ident]['utc'])).total_seconds())
lag = {'samples':len(latencies),'median_seconds':round(median(latencies),3) if latencies else None,'max_seconds':round(max(latencies),3) if latencies else None}
(evidence/'latency.json').write_text(json.dumps(lag,indent=2),encoding='utf-8')
passed = sum(x['passed'] for x in assertions)
lines = [
    '# PostgreSQL → Azure SQL Database 實際 go-live 演練報告', '',
    f"**結果：{result['status']}。** 本文數據由原始 JSONL 與 result.json 產生；未取得證據的項目不宣稱成功。", '',
    '## 結論與信心', '',
    f"- 實際斷言：{passed}/{len(assertions)} 通過。",
    '- 信心：對這次合成資料與已測情境為高；對真實 production 工作負載的適用性尚未驗證。',
    '- 這是本機 Docker 模擬地端，連到真實 Azure SQL Database 的跨引擎遷移演練。',
    '- 實測的是 WAL 近即時增量同步；初始複製在 writers 啟動之前完成。', '',
    '## 已查證事實', '',
    '| 項目 | 實際資料 |','|---|---|',
    f"| 訂閱 | `{cfg['subscription']}` |",
    f"| 資源群組 | `{cfg['resource_group']}` |",
    f"| Azure SQL | `{cfg['server']}.database.windows.net` / `{cfg['database']}` |",
    '| 規格 | East Asia；Basic 5 DTU；2 GB；Entra-only；TLS |',
    '| 來源 | 本機 PostgreSQL 17.12 Docker；loopback 55432 |',
    f"| 執行起點（UTC） | {stamp(first('environment_verified'))} |",
    f"| 完成（UTC） | {stamp(first('rehearsal_passed'))} |",
    f"| 長交易實際持續 | {result.get('long_transaction_seconds','未確認')} 秒 |",
    f"| 停新寫入至目標業務寫入驗證 | {result.get('maintenance_until_target_write_verification_seconds','未確認')} 秒 |",
    f"| 短交易 | {result.get('short_transactions','未確認')} 筆 |",
    f"| 重送跳過 | {result.get('duplicate_transactions_skipped','未確認')} 個交易 |",
    f"| 目標 ledger | {result.get('ledger_transactions','未確認')} 個來源 commit |", '',
    '時間說明：UTC 加 8 小時可換為臺灣時間。維護時間包括長交易排空、資料驗證、重新連線與應用寫入；不是 Azure 平台的 SLA，也不是純 CDC 延遲。', '',
    '## 核心情境的實測結果', '',
    '| 情境 | 證據／結果 |','|---|---|'
]
labels = {
    'long_transaction_started':'長交易已啟動',
    'new_source_write_rejected_during_drain':'drain 階段拒絕新寫入',
    'cutover_gate_rejects_active_long_transaction':'長交易存在時 NO-GO',
    'no_partial_long_transaction_visible':'未提交長交易沒有部分可見結果',
    'short_transactions_replicated_while_long_transaction_open':'長交易期間短交易仍同步',
    'all_source_application_transactions_drained':'來源應用交易排空',
    'target_barrier_received':'目標收到切換 barrier',
    'uncertain_ack_replay_deduplicated':'不確定 ACK 的交易重送去重',
    'cutover_accounts_all_rows_equal':'accounts 全量相同',
    'cutover_journal_all_rows_equal':'journal 全量相同',
    'committed_long_transaction_fully_applied':'長交易提交後完整套用',
    'rollback_and_rejected_write_not_replicated':'rollback 與拒絕的寫入沒有搬到目標',
    'source_app_permissions_fenced':'切換後來源 app 無寫入權限',
    'application_process_succeeded':'獨立應用程序使用切換後連線',
    'azure_sql_post_cutover_business_write':'Azure SQL 業務轉帳成功',
    'post_cutover_write_exists_only_on_target':'新交易只存在目標'
}
for assertion in assertions:
    if assertion['name'] in labels:
        details = {k:v for k,v in assertion.items() if k not in ('event','elapsed_s','name','utc','passed')}
        lines.append(f"| {labels[assertion['name']]} | {'PASS' if assertion['passed'] else 'FAIL'}；`{json.dumps(details,ensure_ascii=False)}` |")
lines += ['', '## 切換前資料驗證', '', '| 表 | 來源／目標筆數 | 來源／目標加總 | SHA-256 相同 |', '|---|---|---|---|']
for table,data in result.get('cutover_comparison',{}).items():
    lines.append(f"| {table} | {data['source_rows']} / {data['target_rows']} | {data['source_sum']} / {data['target_sum']} | {data['source_sha256']==data['target_sha256']} |")
lines += ['', '完整每列比對與 SHA-256 在 `evidence/cutover-comparison.json`。切換後目標接受新寫入，兩端資料開始有意分歧，因此不能拿切換前 checksum 當成切換後仍完全相同的證明。', '',
    '## 同步延遲觀察', '',
    f"30 筆短交易中取得 {lag['samples']} 個 source commit log → target commit log 樣本。中位數 {lag['median_seconds']} 秒、最大 {lag['max_seconds']} 秒。樣本包含一次故障重連、Basic 規格與單執行緒 consumer backlog。這是本機觀測的端到端時間近似值，並非通用效能保證。", '',
    '## 重要時間線（UTC）', '', '| 時間 | 相對秒數 | 事件 |', '|---|---|---|'
]
selected = {'environment_verified','slot_created_before_initial_copy','initial_copy_complete','long_transaction_open','fault_injected_after_target_commit_before_source_ack','cdc_duplicate_skipped','maintenance_started_new_source_writes_disabled','long_transaction_committed','source_fenced_and_barrier_committed','application_route_switched_to_azure_sql','application_process_result','rehearsal_passed','rehearsal_failed'}
for event in events:
    if event['event'] in selected or event.get('name')=='cutover_gate_rejects_active_long_transaction':
        lines.append(f"| {event['utc']} | {event['elapsed_s']} | {event['event']} {event.get('name','')} |")
lines += ['', '## 推論與操作意義', '',
    '- 本次長交易期間短交易可以同步，但切換仍須等待長交易提交；只看已送達的資料或 slot 位置不能證明來源已無未提交變更。',
    '- 保留交易邊界與同交易 ledger 可以處理本次測試的 ACK 不確定重送；沒有測試多 consumer 競爭、來源 crash、目標 failover 或大型交易。',
    '- 本次有明確維護窗口，不能稱為完全零停機。', '',
    '## 建議與未驗證範圍', '',
    '正式遷移前仍需做 schema 與 SQL 相容性分析、線上一致 snapshot、實際流量壓測、WAL 空間監控、Private Endpoint、最小權限、成熟 CDC 工具評估，以及 GO 後的反向資料復原演練。詳細差異、回復界線、重現與清理步驟見 [RUNBOOK.md](RUNBOOK.md)。', '',
    '**GO 後不能直接切回來源：** 目標新增的 journal 1000000 未反向同步，直接切回會遺失這筆交易。', '',
    '## 原始紀錄索引', '',
    '- `evidence/timeline.jsonl`：所有事件、UTC、assertions、LSN、XID。',
    '- `evidence/what-if.json`、`deployment.json`、`database.json`：實際 Azure 變更與設定。',
    '- `evidence/initial-comparison.json`、`cutover-comparison.json`：初始及切換前全量驗證。',
    '- `evidence/target-ledger.json`：目標提交清單。',
    '- `evidence/result.json`、`latency.json`：機器可讀結果。',
    '- `source.sql`、`target.sql`、`rehearse.py`、`app.py`：實際執行內容。',
    '- `operations.md`：環境問題、處理過程；`requirements-lock.txt`：套件版本。', '',
    '## 可放心轉貼的版本', '',
    f"本次已在獨立測試環境完成本機 PostgreSQL → Azure SQL Database 的 WAL 增量同步與 go-live 演練，結果 {result['status']}。測試包含 {result.get('long_transaction_seconds','未確認')} 秒長交易、30 筆短交易、交易 rollback、同步連線中斷重送及切換後應用寫入。長交易未提交時拒絕切換；排空來源交易、確認 barrier 到達並全量核對資料後才開放目標寫入。這是合成資料 lab，初始複製在寫入負載啟動前完成，尚不能代表 production 遷移驗證或零停機保證。", '',
    '## 官方依據', '',
    '- [Microsoft DMS 支援情境](https://learn.microsoft.com/azure/dms/resource-scenario-status)：未列出此跨引擎原生 online 路徑。',
    '- [PostgreSQL logical decoding](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html)：交易變更、slot 與重送處理責任。',
    '- [Microsoft Entra token authentication](https://learn.microsoft.com/sql/connect/python/mssql-python/entra-authentication)：token 連線模式。', ''
]
closeout_path = evidence/'closeout.json'
if closeout_path.exists():
    closeout = json.loads(closeout_path.read_text(encoding='utf-8-sig'))
    lines += ['## 收尾狀態', '',
        f"已於 {closeout['utc']} 移除臨時 IP 防火牆規則並停止本機來源容器；兩端資料與證據保留。Azure SQL 資料庫仍會計費。",
        '需重新查看時可執行 `reopen.ps1` 開放當前 IP 並啟動來源，再執行 `app.py read`。請勿重跑 single-use transfer 或 rehearse.py。',
        '不再需要環境時，請使用 `cleanup.ps1`，核對群組名稱後刪除。',
        '最終防火牆、Entra-only 與容器狀態分別在 `final-firewall-rules.json`、`entra-only.json`、`stopped-container.txt`。', '']
(root/'REPORT.md').write_text('\n'.join(lines),encoding='utf-8')
print(json.dumps({'report':str(root/'REPORT.md'),'status':result['status'],'assertions_passed':passed,'assertions':len(assertions),'latency':lag},ensure_ascii=False))
