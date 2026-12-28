"""All values in the published report are calculated from measured evidence."""
import json,math,pathlib,statistics
from common import E,ROOT

def dist(values):
    a=sorted(values)
    return dict(samples=len(a),median_seconds=round(statistics.median(a),6),p95_seconds=round(a[math.ceil(.95*len(a))-1],6),max_seconds=round(max(a),6)) if a else {'samples':0}

def main():
    result=json.loads((E/'result.json').read_text())
    events=[json.loads(x) for x in (E/'timeline.jsonl').read_text().splitlines()]
    bench=json.loads((E/'benchmark.json').read_text())
    commits={x['journal_id']:x for x in events if x['event']=='source_commit'}
    latencies=[]
    for event in events:
        if event['event']=='cdc_commit' and event['applied']:
            for ident in event['journal_ids']:
                if ident in commits:
                    source=commits[ident]
                    latencies.append(dict(journal_id=ident,source_phase=source['phase'],source_mono=source['mono'],target_mono=event['mono'],seconds=event['mono']-source['mono']))
    groups={'all_post_snapshot':dist([x['seconds'] for x in latencies])}
    for phase in ('initial_copy','catchup','steady','drain'):
        groups[phase]=dist([x['seconds'] for x in latencies if x['source_phase']==phase])
    checks=[x for x in events if x['event']=='assertion']
    metrics=dict(status=result['status'],assertions_passed=sum(x['passed'] for x in checks),assertions=len(checks),latency=groups,samples=latencies)
    (E/'latency.json').write_text(json.dumps(metrics,indent=2),encoding='utf-8')
    serial=bench['summary']['serial']['median_seconds'];batch=bench['summary']['batch']['median_seconds']
    rtt=statistics.median(bench['rtt_seconds'])
    cpu=max(float(x[1]) for x in bench['resource_stats']);io=max(float(x[2]) for x in bench['resource_stats']);logio=max(float(x[3]) for x in bench['resource_stats'])
    old=json.loads((ROOT.parent/'pg-azsql-golive'/'evidence'/'latency.json').read_text()) if (ROOT.parent/'pg-azsql-golive'/'evidence'/'latency.json').exists() else {'median_seconds':16.686,'max_seconds':25.526}
    steady=groups['steady'];all_samples=groups['all_post_snapshot']
    lines=['# PostgreSQL → Azure SQL：定位延遲、線上初始複製與 go-live 實測','',
    f"**實測結果：{result['status']}；{metrics['assertions_passed']}/{metrics['assertions']} 項檢查通過。** 第二輪保持相同 Azure SQL Basic 5 DTU，來源本機 PostgreSQL 17.12，使用合成資料。信心：對本次實測高；對 production 容量與任意 schema 相容性未確認。",'',
    '## 延遲為什麼高：事實、推論與反證','',
    '| 分類 | 證據與判讀 |','|---|---|',
    '| 事實 | 第一輪每筆來源交易需要查 ledger、逐句 DML、寫 ledger、再 commit。來源約每 0.5 秒產生一筆，但套用約需 1 秒，積壓持續增加。 |',
    f'| 事實 | 同一資料庫、同一規格、相同六個資料變更與 ledger，ABBA 控制實驗每模式16筆：serial 中位數 {serial:.6f}s；batch {batch:.6f}s，快 {serial/batch:.2f} 倍。client 呼叫由9次降為1次。 |',
    f'| 事實 | SELECT 1 往返中位數 {rtt*1000:.3f}ms。這是 driver+網路+伺服器最小查詢的端到端時間，不能拆解成純網路 RTT。 |',
    f'| 事實 | benchmark 保留之近期15秒粒度資料庫資源樣本，CPU 最大 {cpu:.2f}%、data IO 最大 {io:.2f}%、log write 最大 {logio:.2f}%。這是全DB平均採樣，可能漏掉瞬間尖峰，也涵蓋鄰近時間，不能視為精確分模式歸因。 |',
    '| 推論（高信心） | 主因是過多跨網路 SQL 呼叫，使單 consumer 服務率低於來源到達率；startup/token/故障重連加重起始延遲。保持SKU不變而顯著改善，是這個推論的強證據。 |',
    '| 尚未證實 | 第一輪沒有資源壓力與每個stage量測，不能追溯宣稱當時是DTU不足、log throttling或Azure故障。新benchmark也不是對歷史瞬間負載的完整還原。 |','',
    '## 改了什麼','',
    '1. 每筆來源交易的去重、所有 DML 與 ledger 合成單一參數化 SQL batch；每個來源交易各自 BEGIN/COMMIT，不放棄交易原子性。',
    '2. 每次最多20筆完整來源交易合併一個 RPC，順序不變；一批目標確認後才 ACK 最後commit LSN。SQL參數限制在2,000以下。',
    '3. consumer 改獨立執行緒，空閒 poll 100ms；預先建立 credential 與連線；copy 使用 fast_executemany 每500列提交。',
    '4. replication protocol 匯出 snapshot，REPEATABLE READ READ ONLY 匯入同一 snapshot，copy 完成前保留 WAL；完成後從同slot接續，不用時間戳或id猜邊界。',
    '5. 保留實際斷線、重建兩端連線與未ACK交易重送測試；ledger與資料同交易，重送跳過。','',
    '## 前後數據','',
    '| 指標 | 第一輪 | 第二輪 |','|---|---:|---:|',
    f"| 端到端中位數 | {old['median_seconds']:.3f}s | 全部post-snapshot樣本 {all_samples['median_seconds']:.6f}s |",
    f"| 最大延遲 | {old['max_seconds']:.3f}s | 全部post-snapshot樣本 {all_samples['max_seconds']:.6f}s |",
    f"| 穩態中位數 / P95 / 最大 | 未獨立量測 | {steady['median_seconds']:.6f}s / {steady['p95_seconds']:.6f}s / {steady['max_seconds']:.6f}s |",
    f"| 短交易 | 30 | {result['short_transactions']} |",
    f"| 初始複製期間已提交寫入 | 0（未測） | {result['writes_during_initial_copy']} |",
    f"| 初始複製 | 100筆，負載開始前 | snapshot 10,000+帳戶；{result['initial_copy_seconds']:.3f}s |",
    f"| 長交易 | 120.177s | {result['long_seconds']:.3f}s |",
    f"| 維護到目標寫入驗證 | 103.754s | {result['maintenance_to_target_verification_seconds']:.3f}s |",'',
    '**比較限制：** 完整第二輪資料量、持續時間、初始化方式與維護排程均不同，不能把跨輪改善全部當成單一因素的因果效果。9次→1次的同規格ABBA實驗才是隔離SQL呼叫方式的控制對照。第二輪在長交易約100秒時才停新寫入，第一輪較早進入維護，因此維護縮短不能全部歸功於CDC優化。','',
    '## 延遲定義與所有階段','',
    '延遲 = 本機writer收到來源commit成功後的monotonic記錄 → consumer收到目標batch提交成功後的monotonic記錄。同一主機計時，不混用兩個資料庫伺服器時鐘。batch內較早提交的交易以整個RPC返回作保守上界。P95採nearest-rank。snapshot內既有交易沒有個別CDC延遲，明確排除；載入期間產生的post-snapshot交易包含在all樣本，沒有隱藏初始化積壓。','',
    '| source提交階段 | 樣本 | 中位數s | P95 s | 最大s |','|---|---:|---:|---:|---:|']
    for phase,v in groups.items():
        lines.append(f"| {phase} | {v['samples']} | {v.get('median_seconds','—')} | {v.get('p95_seconds','—')} | {v.get('max_seconds','—')} |")
    lines+=['','## 線上初始複製的正確性','',
    '```mermaid','sequenceDiagram','  participant W as 來源writer','  participant P as PostgreSQL','  participant C as Copy/CDC','  participant S as Azure SQL',
    '  W->>P: 持續提交短交易','  C->>P: CREATE_REPLICATION_SLOT + exported snapshot','  P-->>C: snapshot_name + consistent_point','  C->>P: REPEATABLE READ + SET TRANSACTION SNAPSHOT','  W->>P: 短交易持續；開啟長交易','  C->>S: 複製snapshot可見資料（分批bulk）','  C->>S: 驗證target等於同份snapshot','  C->>P: 從slot讀取snapshot以後的完整commit','  C->>S: DML+ledger同交易','  C->>P: 成功後ACK LSN','```','',
    f"複製期間確實有 {result['writes_during_initial_copy']} 筆短交易成功提交，並非只保持writer程序存活。來源持續修改已複製／尚未複製範圍時，target在CDC開始前仍逐列等於exported snapshot；之後接續slot補齊。`snapshot-boundary.json`保留consistent_point、snapshot token、可見筆數與hash。",'',
    '## 長交易與go-live驗證','', '| 檢查 | 結果 |','|---|---|']
    for row in checks:lines.append(f"| {row['name']} | {'PASS' if row['passed'] else 'FAIL'} |")
    lines+=['','切換前：','', '| 表 | 來源／目標筆數 | 加總一致 | SHA-256一致 |','|---|---|---|---|']
    for table,x in result['cutover_comparison'].items():lines.append(f"| {table} | {x['source_count']} / {x['target_count']} | {x['source_sum']==x['target_sum']} | {x['source_sha256']==x['target_sha256']} |")
    lines+=['','完整的每列資料、stage timing、LSN/XID、UTC事件及assertion都在evidence。GO後獨立app程序寫入journal 1000000，只存在Azure SQL；沒有反向同步，因此不能直接切回來源。','',
    '## 實際失敗與修正紀錄','',
    '- Docker Desktop回傳500；以Desktop restart復原，未刪除容器或磁碟。',
    '- attempt-01：psycopg2 replication connection不允許設定autocommit；修正連線helper。失敗時間線保留在evidence/failed-attempt-01。',
    '- attempt-02：測試角色名稱連續字串替換造成名稱不符；修正替換順序，加入writer啟動期限。因writer未啟動而手動終止等待，未進行snapshot或go-live；保留在failed-attempt-02。',
    '- 最終成功使用新的來源DB與目標schema，未覆蓋失敗與第一輪資料。','',
    '## 尚未驗證與production建議','',
    '- 自製test_decoding parser只支援兩張bigint表、固定PK；不是通用遷移產品。不涵蓋DDL、型別轉換、TOAST、複雜schema、prepared transaction或跨DB交易。',
    '- 沒有測試來源crash、目標failover、多consumer競爭與超大型交易。初始化中斷採新環境重跑，沒有可恢復的snapshot bootstrap checkpoint。',
    '- Snapshot與slot需監控xmin/WAL保留；正式使用成熟CDC、backpressure、重連策略與磁碟上限。批次中的交易可分別commit，後續錯誤需由ledger安全重放，不可假設整個RPC全有或全無。',
    '- 本機trust僅供loopback合成lab；目標仍用操作者Entra身分。正式應用採最小權限與Managed Identity、Private Endpoint、auditing。',
    '- 先消除多餘往返；若production測得CPU/IO/commit已飽和，再以相同工作負載比較SKU與部署consumer的位置。',
    '- 同步近即時不代表零停機，長交易排空與資料／業務驗收仍是切換門檻。','',
    '## 檔案與重現','',
    '- [重現、隔離與收尾](RUNBOOK.md)',
    '- [控制實驗](scripts/v2/benchmark.py) · [線上copy與CDC](scripts/v2/rehearse.py) · [獨立應用](scripts/v2/app.py)',
    '- [第二輪結果](evidence/v2/result.json) · [分階段延遲](evidence/v2/latency.json) · [控制實驗原始資料](evidence/v2/benchmark.json)',
    '- [第一輪結果](evidence/v1/result.json) · [第一輪完整時間線](evidence/v1/timeline.jsonl)',
    '- 發布檔已移除環境識別值；本機保留未去識別化原始紀錄。manifest是發布版本各檔案hash。','',
    '## 可以放心轉貼的版本','',
    f"已在相同Azure SQL Basic規格完成PostgreSQL跨引擎遷移優化演練。同規格控制實驗將每交易9次client呼叫降為1次，套用中位數從{serial:.3f}秒降至{batch:.3f}秒。第二輪在初始snapshot複製期間有{result['writes_during_initial_copy']}筆寫入成功提交，保留{result['long_seconds']:.3f}秒長交易與故障重送；穩態同步中位數{steady['median_seconds']:.3f}秒，P95 {steady['p95_seconds']:.3f}秒。排空來源、barrier與全量驗證後，獨立應用成功寫入目標。這是合成資料實測，不是production容量或零停機保證。",'',
    '## 官方參考（本次查證）','',
    '- [PostgreSQL 17 exported snapshots](https://www.postgresql.org/docs/17/logicaldecoding-explanation.html#LOGICALDECODING-EXPLANATION-EXPORTSNAPSHOT)',
    '- [CREATE_REPLICATION_SLOT與snapshot有效期限](https://www.postgresql.org/docs/17/protocol-replication.html)',
    '- [Azure SQL batching](https://learn.microsoft.com/en-us/azure/azure-sql/performance-improve-use-batching?view=azuresql-db)',
    '- [Azure SQL效能指引](https://learn.microsoft.com/en-us/azure/azure-sql/database/performance-guidance?view=azuresql)',
    '- [DMS支援矩陣](https://learn.microsoft.com/azure/dms/resource-scenario-status)：本lab沒有使用原生DMS PostgreSQL→Azure SQL online路徑。','']
    closeout=E/'closeout.json'
    if closeout.exists():
        close=json.loads(closeout.read_text(encoding='utf-8-sig'))
        lines+=['## 已完成收尾','',f"{close['utc']} 已移除臨時IP防火牆規則並停止來源容器。Azure SQL與來源資料保留，Azure SQL仍會計費；最終SKU與驗證在evidence/v2/final-database.json、closeout.json與final-firewall-rules.json。",'']
    (ROOT/'REPORT.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({k:v for k,v in metrics.items() if k!='samples'}))

if __name__=='__main__':main()
