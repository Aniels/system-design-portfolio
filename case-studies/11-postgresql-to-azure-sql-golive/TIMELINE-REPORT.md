# 兩輪遷移事件時間報告

**[互動時間圖：下載、操作與驗證](INTERACTIVE.md)** — 切換兩輪、放大切換階段，點選事件查看原始證據；紅線標出GO。

**結論（高信心）：** 兩輪都先等待來源長交易提交、確認最後barrier並核對資料，再切到Azure SQL。第一輪先完成初始複製才寫入；第二輪的初始複製與短交易、長交易重疊，之後用同一slot的WAL追平。

這份報告只重新整理既有證據，沒有重新執行遷移，也沒有改動資料庫。圖上的數字可由原始JSONL行號追溯。圖以日誌elapsed_s（毫秒精度）相減，與函式內部高精度timer可能相差約1毫秒。

## 怎麼讀圖

- 總覽兩圖共用秒數尺度，**各輪T+0＝環境確認完成**，不是程式啟動或Azure資源部署起點。橫向看先後，垂直對齊看平行。
- 實心條是兩個事件點之間的窗口；來源短交易條上的細刻線是實際提交。這不表示每一秒都在執行SQL。
- CDC虛線淡色條只表示「首次觀察到目標commit → 最後ACK」；細刻線才是目標提交批次。**整條不代表持續傳輸、CPU忙碌或交易被鎖住。**
- 菱形是NO-GO／GO里程碑；NO-GO只在圖上該時刻被檢查，沒有假設每毫秒都執行切換檢查。
- 複製期間來源寫入可持續；這不表示初始copy與CDC同時向同一目標表寫入。第二輪先copy，再套用WAL。

## 1. 同尺度總覽：事件順序與平行關係

![兩輪遷移總覽](timeline/migration-overview.png)

[向量SVG](timeline/migration-overview.svg) · [起訖資料CSV](timeline/intervals.csv)

**第一輪看這裡：** 初始載入在T+7.406s結束，首筆短交易在T+7.471s提交，沒有重疊。長交易尚未提交時，CDC刻線已顯示短交易陸續抵達目標；後面的大段空白是等待，不是一直搬資料。

**第二輪看這裡：** 初始載入T+4.054～15.699s；短交易從T+1.899s起已持續提交，長交易在T+4.066s開啟。copy窗口內有22筆成功提交，與長交易重疊11.633s。copy完成後才把累積WAL套到目標，接著進入穩態。

## 2. 切換放大：長交易提交後，還需要什麼？

![切換最後幾秒放大圖](timeline/cutover-detail.png)

[向量SVG](timeline/cutover-detail.svg)

共同依賴順序是：來源停止接受新業務寫入 → 既有長交易提交／排空 → 撤銷來源app寫入權限並取得表鎖 → 來源barrier提交 → 目標套用barrier且確認 → 全量與權限核對 → GO → 獨立應用連Azure SQL、寫入並驗證。
來源barrier與目標套用長交易可以時間重疊：來源在長交易提交後即可提交barrier，consumer則依commit順序套用長交易與barrier。兩端平行，目標的交易順序仍不改變。

## 3. 主要窗口與持續時間

| 觀測指標 | 第一輪 | 第二輪 |
|---|---:|---:|
| 環境確認→PASS | 136.090s | 128.629s |
| 初始載入觀測窗¹ | 7.104s | 11.645s |
| 長交易開啟→提交 | 120.177s | 120.015s |
| 故障復原觀測窗² | 4.023s | 1.955s |
| 停新寫入→目標業務驗證（日誌起訖） | 103.740s | 24.161s |
| 停新寫入→長交易提交 | 95.426s | 19.929s |
| 來源barrier提交→目標barrier commit | 1.603s | 0.411s |
| GO→目標業務驗證 | 5.747s | 3.312s |
| 初始載入期間成功提交的短交易 | 0筆 | 22筆 |
| 初始載入∩長交易重疊 | 0.000s | 11.633s |

¹ 第一輪沒有獨立copy-start打點，採slot建立→copy與核對完成，不能稱為純bulk copy耗時。第二輪初始載入窗口亦包含連線、copy和核對，並非只計網路傳輸。
² 第一輪沒有reconnected事件，採故障→首次去重；第二輪採故障→重連完成。這兩個窗口終點不同，不可直接解讀成故障復原速度提升倍數。

### 維護時間的計時邊界

| 定義 | 第一輪 | 第二輪 |
|---|---:|---:|
| 日誌：停新寫入事件→目標業務驗證事件 | 103.740s | 24.161s |
| 原result.json內腳本計時 | 103.754s | 24.478s |

這不是數據矛盾：第一輪timer在更新admission前啟動、日誌在更新後打點；第二輪result的timer讀值發生在資料／資源紀錄輸出後，稍晚於業務驗證事件。新圖統一使用明確日誌起訖，不修改歷史result。
第二輪在長交易約100秒才進入維護，第一輪較早停寫；因此維護縮短同時受到排程策略影響，不能全部歸功於批次化。

## 4. 每輪事件明細（UTC）

### 第一輪：2026-12-28

原始證據：[完整時間線](evidence/v1/timeline.jsonl)；T+0 = `2026-12-28T10:34:22.303012+00:00`。

| 相對秒數 | UTC時間 | 事件／確認點 | 原始行號 |
|---:|---|---|---:|
| 0.302 | 10:34:22.605 | 建立slot<br>`slot_created_before_initial_copy` | 2 |
| 7.406 | 10:34:29.709 | 初始copy與核對完成<br>`initial_copy_complete` | 5 |
| 7.446 | 10:34:29.749 | 開啟長交易<br>`long_transaction_open` | 6 |
| 11.871 | 10:34:34.174 | 目標commit後、來源ACK前注入故障<br>`fault_injected_after_target_commit_before_source_ack` | 18 |
| 15.894 | 10:34:38.197 | 首次重送去重<br>`cdc_duplicate_skipped` | 27 |
| 32.197 | 10:34:54.500 | 停止接受來源新寫入<br>`maintenance_started_new_source_writes_disabled` | 73 |
| 48.624 | 10:35:10.927 | NO-GO：長交易仍未提交<br>`cutover_gate_rejects_active_long_transaction` | 107 |
| 127.623 | 10:36:29.926 | 長交易提交<br>`long_transaction_committed` | 111 |
| 127.941 | 10:36:30.244 | 來源fence與barrier已提交<br>`source_fenced_and_barrier_committed` | 115 |
| 129.544 | 10:36:31.847 | 目標commit（barrier）<br>`cdc_target_committed` | 120 |
| 129.707 | 10:36:32.010 | 已確認目標收到barrier<br>`target_barrier_received` | 122 |
| 130.187 | 10:36:32.490 | 來源app寫入權限已fence<br>`source_app_permissions_fenced` | 128 |
| 130.190 | 10:36:32.493 | GO：應用路由切換<br>`application_route_switched_to_azure_sql` | 129 |
| 135.808 | 10:36:38.111 | 獨立應用程序已返回<br>`application_process_result` | 130 |
| 135.937 | 10:36:38.240 | 目標業務寫入驗證完成<br>`azure_sql_post_cutover_business_write` | 132 |
| 136.090 | 10:36:38.393 | 演練PASS<br>`rehearsal_passed` | 134 |

PASS後，到收尾完成記錄 `2026-12-28T10:38:02.7749434Z` 的間隔為 **84.381s**。這段包含證據保存、報告處理與收尾操作，不是單獨的防火牆刪除或容器停止耗時。

### 第二輪：2026-12-28

原始證據：[完整時間線](evidence/v2/timeline.jsonl)；T+0 = `2026-12-28T10:56:50.422161+00:00`。

| 相對秒數 | UTC時間 | 事件／確認點 | 原始行號 |
|---:|---|---|---:|
| 4.032 | 10:56:54.454 | 匯出slot snapshot<br>`snapshot_exported` | 7 |
| 4.054 | 10:56:54.476 | 開始一致snapshot載入<br>`initial_copy_started` | 8 |
| 4.066 | 10:56:54.488 | 開啟長交易<br>`long_open` | 9 |
| 15.699 | 10:57:06.121 | 一致snapshot載入與核對完成<br>`initial_copy_finished` | 58 |
| 19.851 | 10:57:10.273 | 目標commit後、來源ACK前注入故障<br>`fault_after_target_commit_before_ack` | 87 |
| 21.806 | 10:57:12.227 | 故障後重連完成<br>`fault_reconnected` | 92 |
| 24.478 | 10:57:14.900 | 追平標記已確認，開始穩態觀測<br>`steady_started` | 119 |
| 39.280 | 10:57:29.702 | NO-GO：長交易仍未提交<br>`no_go_for_long_transaction` | 226 |
| 104.152 | 10:58:34.574 | 停止接受來源新寫入<br>`maintenance_started` | 611 |
| 124.081 | 10:58:54.503 | 長交易提交<br>`long_commit` | 615 |
| 124.189 | 10:58:54.610 | 來源fence與barrier已提交<br>`final_barrier_committed` | 618 |
| 124.600 | 10:58:55.021 | 目標commit（barrier）<br>`cdc_commit` | 623 |
| 124.616 | 10:58:55.038 | 已確認barrier並停止CDC<br>`cdc_stopped_cleanly` | 625 |
| 124.999 | 10:58:55.420 | 來源app寫入權限已fence<br>`source_permissions_fenced` | 631 |
| 125.001 | 10:58:55.422 | GO：應用路由切換<br>`route_switched` | 632 |
| 128.247 | 10:58:58.669 | 獨立應用程序已返回<br>`app_result` | 633 |
| 128.313 | 10:58:58.735 | 目標業務寫入驗證完成<br>`target_business_write_verified` | 635 |
| 128.629 | 10:58:59.051 | 演練PASS<br>`rehearsal_passed` | 637 |

PASS後，到收尾完成記錄 `2026-12-28T11:00:20.9138437Z` 的間隔為 **81.863s**。這段包含證據保存、報告處理與收尾操作，不是單獨的防火牆刪除或容器停止耗時。

## 5. 完整演練旅程與未量測區段

```mermaid
flowchart TD
  P[準備：資源／網路／來源容器] --> V1[第一輪成功演練]
  V1 --> C1[保存證據與收尾]
  C1 --> B[同Basic規格ABBA瓶頸實驗]
  B --> F1[第二輪attempt-01：replication connection問題]
  F1 --> F2[attempt-02：帳號替換問題]
  F2 --> V2[修正後第二輪成功演練]
  V2 --> C2[保存證據與收尾]
  C2 --> G[GitHub案例與本時間報告]
```

這張旅程圖只有先後順序，**不按比例**。部署準備、ABBA實驗的完整起訖、Docker復原與報告製作並未都有獨立時間打點，目前無法確認各自精確耗時；不能用檔案修改時間補成實測時間。
兩次修正前嘗試沒有完成遷移，因此不混入成功輪次的總覽；其紀錄仍保留：[attempt-01](evidence/v2/failed-attempt-01/timeline.jsonl)、[attempt-02](evidence/v2/failed-attempt-02/failure.json)。

## 6. 事實、推論與建議

| 類別 | 判讀 |
|---|---|
| 事實（高信心） | 第一輪copy完成後才出現首筆來源提交；第二輪在copy窗口內有22筆來源提交，長交易也在copy期間開啟。 |
| 事實（高信心） | 長交易未提交時，短交易已在目標commit；長交易不是阻擋所有短交易同步的全域鎖。 |
| 事實（高信心） | 兩輪GO都晚於長交易提交、barrier套用與資料／權限核對，且有獨立應用寫入證據。 |
| 推論 | 停寫時間早晚會改變等待長交易的維護時間；評估改善時要把等待、最終追平、核對與新應用啟動拆開。 |
| 建議 | 正式演練增加copy／CDC啟動、barrier-received、連線／應用啟動及每個收尾操作的begin/end打點，再比較同定義窗口。 |
| 邊界 | 圖僅覆蓋兩輪合成lab；不證明production零停機、任意schema相容性或反向遷移能力。GO後無reverse CDC，不能直接切回來源。 |

## 7. 可追溯資料與重現

- [時間模型JSON](timeline/timeline-data.json)：每條bar的UTC、相對秒數、起訖原始行號。
- [完整事件CSV](timeline/events.csv)：兩輪全部事件，不只圖上里程碑。
- [窗口CSV](timeline/intervals.csv)：可自行在Excel／分析工具重畫Gantt。
- [產圖程式](scripts/timeline/generate.py) · [繪圖套件](scripts/timeline/requirements.txt) · [離線檢查](scripts/timeline/verify.py)。
- [原完整遷移與優化報告](README.md) · [操作手冊](RUNBOOK.md)。

```sh
python -m pip install -r scripts/timeline/requirements.txt
python scripts/timeline/generate.py --font /path/to/NotoSansCJK-Regular.ttc
python scripts/timeline/verify.py
```

Windows可自動選Microsoft JhengHei，Linux需有Noto Sans CJK或以--font指定。圖可重生，不需Azure權限。PNG供GitHub直接閱讀；SVG字形轉為path，避免閱讀者缺少中文字型。

## 可以放心轉貼的版本

兩輪遷移時間圖顯示：第一輪先複製再啟動寫入；第二輪的初始複製與來源持續寫入、長交易同時進行，複製後由WAL追平。兩輪都等待長交易提交，再確認最後barrier與全量資料，才切到Azure SQL並驗證新應用寫入。圖中明確區分作業窗口、實際提交點與未量測區段，避免把長交易等待誤認為CDC一直在傳輸。
