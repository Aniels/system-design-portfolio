# 第二輪：實測瓶頸、線上一致 snapshot、持續寫入與長交易

- 保留第一輪所有檔案與資料，Azure SKU 維持 Basic 5 DTU。
- 新來源 DB `golive_v2`；新目標 schema `r2`；不覆寫 dbo 第一輪表。
- 控制實驗 ABBA：相同六個資料變更與 ledger，serial 9 次 client 呼叫、batch 1 次；每模式 16 筆。記錄 SELECT 1 RTT 與 CPU／data IO／log IO。
- 使用 replication protocol CREATE_REPLICATION_SLOT ... SNAPSHOT 'export'，REPEATABLE READ READ ONLY 匯入同一 snapshot，再複製 10,000 帳戶與 snapshot 可見 journal。writer 在 slot 建立前已運作，複製期間繼續寫入。
- snapshot 完成以前不把 CDC 套用到 baseline；保留 WAL。載入後用 slot 補齊，沒有任意 timestamp／id high-water mark。
- 批次 SQL 減少跨網路往返；每來源交易仍各自 BEGIN/COMMIT，ledger 同交易。每批最多20個交易、少於2,100個參數。
- CDC 獨立執行緒，100ms idle poll；token/connection 預熱；來源 ACK 一批一次。保留 commit 後 ACK 前斷線與真實重新連線測試。
- 複製期間啟動120秒長交易，短交易維持每秒約2筆至維護窗口。未提交時 NO-GO；排空、fence、barrier與全量比對後，再由獨立程序寫入Azure SQL。
- 記錄 initial-load、catchup、steady-state、fault、cutover 等階段，區分所有樣本與穩態延遲。
- 只將去識別化紀錄、程式、報告與重現步驟發布至 Aniels/system-design-portfolio；不發布 token、出口IP、訂閱／tenant／物件ID與本機絕對路徑。
- 收尾撤銷 IP rule、停止容器，保留資料並提示持續費用。
