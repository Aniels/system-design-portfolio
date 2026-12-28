# 操作記錄

所有檔案位置相對於本目錄。執行結果以 evidence 的原始檔為準。

1. Azure MCP `group_list` 成功讀取指定訂閱，發現三個原有群組，未修改它們。
2. `az account show` 在 sandbox 遭 az.sess 寫入權限拒絕；升權後成功，訂閱 Enabled，tenant <REDACTED_GUID>。
3. Docker 最初回報找不到 dockerDesktopLinuxEngine pipe。以背景方式啟動 Docker Desktop 後版本 28.0.4。
4. 本機既有 ODBC Driver 17；建立目錄內 .venv，安裝 pyodbc、psycopg2-binary、azure-identity。
5. 查詢訂閱 policy assignments，兩項標籤／extension policy 與 SecurityCenterBuiltIn；資源群組建立時帶入標籤。
6. 查詢 Microsoft.Sql resource provider，latest API 為 2026-11-01-preview，East Asia 在可用地區清單。
7. 建立本機來源：

```powershell
docker run -d --name pggolive-source-20261228 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=golive -p 127.0.0.1:55432:5432 postgres:17 -c wal_level=logical -c max_replication_slots=4 -c max_wal_senders=4
```

8. Image digest：sha256:00bac32e99d4924150fa2a55aa5ae7ef0cea493b04f9484af55219ca20152a57。容器 PostgreSQL 17.12。
9. 在 decoder_probe 暫存資料庫測試 BEGIN / INSERT / COMMIT 格式，get_changes 到 COMMIT LSN 0/1DC50D0 後再次 peek 是零筆；probe_slot 已移除。
10. 執行 provision.ps1，resource group / what-if / deployment / database 證據存 evidence。what-if 僅 Create，Succeeded。
11. source.sql、target.sql、rehearse.py、app.py 保留可檢視程式；rehearse.py 在真正資料寫入前先完成兩端連線驗證。
12. 2026-12-28T10:34:22Z 到 10:36:38Z 執行正式 lab，所有斷言通過；長交易 120.177 秒，維護至目標業務寫入驗證 103.754 秒。詳細事件在 timeline.jsonl。
13. 收尾首次刪除 firewall rule 時，CLI 回報不接受 `--yes`，未刪除任何規則。已移除該多餘參數後重試；結果以 closeout.json 與 final-firewall-rules.json 為準。
