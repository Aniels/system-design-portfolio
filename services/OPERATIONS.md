# 單機部署與復原

適用於受信任的單一組織、專用 Linux 主機、具 systemd credentials 及 DynamicUser 的 systemd、Node.js 24、curl、openssl。範例假設兩個管理埠 8311、8312 空閒，/opt/aj 和 /etc/aj 專供本專案。先在預備環境操作。不要在共享主機直接執行安裝程式。

## 1. 設定與安裝

使用已審查的 commit。以下在 services 目錄操作。先以一般帳戶執行 `node --test`，確認 Node 在 /usr/local/bin 或 /usr/bin。以 root 首次初始化，先替換下列示例域名。請勿將真實設定、金鑰或備份放入 git。

```sh
set -eu
umask 077
install -d -m 700 /etc/aj
for s in links stock; do
  test ! -e "/etc/aj/$s.key"
  openssl rand -hex 32 > "/etc/aj/$s.key"
done
printf '%s\n' 'ORIGIN=https://go.example.org' 'HOSTS=example.org,docs.example.org' > /etc/aj/links.env
printf '%s\n' 'TENANT=warehouse-a' > /etc/aj/stock.env
sh install.sh
```

更新時僅在備份後執行 `sh install.sh`。安裝程式會安裝 aj@.service、切換 /opt/aj/current、重啟兩個程序，成功後啟用開機服務。啟動檢查失敗時嘗試切回前一版程式。記錄輸出的目錄名並保留舊版。首次安裝沒有前一版。程式回滾不會還原設定、unit 或資料庫，這三者需要獨立備份。資料庫版本不相容時拒絕啟動。

各服務獨立金鑰，單一受信任管理員模型。每個庫存服務實例固定一個 TENANT，請勿更換既有實例的租戶名稱。透過密碼管理器安全傳遞金鑰。輪替時以新隨機金鑰原子替換對應 key 檔，重啟該 unit，驗證舊金鑰收到 401。需要多人分權與可歸責稽核時，先整合組織身分服務與角色授權。

## 2. 驗收網路邊界

在管理電腦執行 `ssh -N -L 8311:127.0.0.1:8311 -L 8312:127.0.0.1:8312 user@host`，以本機網址操作。依 [操作流程](README.md) 建立測試資料，使用正式 ORIGIN 時仍可先在主機本機檢查轉址。切勿將管理埠或資料庫暴露在網際網路。

公開轉址需自行管理網域與 TLS。將 [Caddyfile](Caddyfile) 中的 `{$LINK_DOMAIN}` 替換成與 ORIGIN 相同的主機名，不含 scheme。設定 DNS 至預備主機，放行公開 80/443，限制 SSH 來源，關閉其他外部連入。先用 `caddy validate --config ./Caddyfile --adapter caddyfile` 驗證，再合併到現有 Caddy 設定並重新載入。入口另設符合流量預算的速率限制。請勿直接覆蓋其他站台。

執行 `LINK_DOMAIN=go.example.org sh smoke.sh`，以實際主機名替換範例。再從外網確認一筆真實短碼的 HTTPS 302、Location、撤銷後 410，以及管理路由 404。正式 DNS 切換前驗證憑證、入口限流、目標網站與回切程序。未完成前保持私有。

## 3. 備份與還原演練

以 root 執行。每次使用新目錄。快照含信箱與 URL，限制讀取權限，加密後複製至獨立儲存空間。設定每日排程並監測最後成功時間，依核准的可容忍資料損失縮短間隔。

```sh
set -eu
umask 077
install -d -m 700 /var/backups/aj
stamp=$(date -u +%Y%m%dT%H%M%SZ)
for s in links stock; do
  SERVICE="$s" DB_FILE="/var/lib/aj-$s/app.db" node /opt/aj/current/backup.mjs "/var/backups/aj/$s-$stamp"
done
```

先在隔離主機演練。停止該 unit，保留原資料庫與 WAL、SHM 整組檔案。將通過驗證的 snapshot.db 複製到空的對應 StateDirectory，命名 app.db，使用原目錄的 owner/group 並設權限 0600。不要混用舊 WAL。啟動後檢查版本、批次可用量、已知重播結果及事件序號。還原可能使撤銷失效或讓舊預留復活，須對帳快照後的異動及外部處理紀錄，完成後才開放流量。每次演練紀錄資料時間差及實際復原耗時。

## 4. 監控與回滾

- `journalctl -u aj@links -u aj@stock --since today` 查看 request ID、狀態、耗時。對外僅轉址，不記錄請求內容或授權標頭。另檢查反向代理日誌保留政策。
- 監測服務重啟、5xx、429、延遲分位數、磁碟、水位成長、備份年齡與未完成預留。ready 僅確認可讀，應另用隔離測試批次做寫入探測。事件與重播紀錄不會自動清理，上線前需核准個資保留、刪除與容量策略。
- 任何超額扣減、重複提交、權限外洩或持續 5xx，先關閉入口並停止寫入。保留故障現場與日誌。確認前版相容後，將舊版以 `ln -s /opt/aj/release.OLD /opt/aj/rollback` 建立連結，再執行 `mv -Tf /opt/aj/rollback /opt/aj/current` 和 `systemctl restart aj@links aj@stock`。重跑 smoke 與操作驗收，核對資料後再開放。
- 上線前以預期讀寫比、尖峰和持續時間壓測目標主機。請事先設定延遲、錯誤率、RPO/RTO 和成本門檻。未測出可接受容量，或需要零停機與跨區備援時，不採用此單機部署。

## 驗證紀錄

在隔離工作區以 Node 24.24.0 跑過四組 HTTP 測試十輪、原 Python 三項測試、雙程序啟動與本機 smoke、systemd 257 unit 靜態驗證。測試故意透過 SQLite trigger 造成一次錯誤，日誌中 errcode 1811 是此情境的預期輸出。

瀏覽器流程以 `python3 ui_test.py` 執行，需要 Python Playwright 及 Chromium。未能在本機執行瀏覽器、完整 systemd 安裝、Caddy/TLS、外網測試與正式負載驗收。部署時請另記錄主機、版本、測試結果與回滾時間。
