# 互動式遷移時間圖

**[下載互動HTML](https://github.com/Aniels/system-design-portfolio/raw/refs/heads/main/case-studies/11-postgresql-to-azure-sql-golive/interactive-timeline.html)**，儲存後用瀏覽器開啟即可。不需安裝套件、不需啟動伺服器、不連線Azure。GitHub的HTML檔案頁會顯示程式碼，並不是可直接操作的網站；請下載後開啟。

[檢視HTML檔案](interactive-timeline.html) · [原完整時間報告](TIMELINE-REPORT.md) · [實測與瓶頸](README.md)

## 先看切換點

- 頁首固定顯示當前演練的 **GO相對秒數與UTC**，圖上的紅色直線與旗標是同一個切換點。
- 第一輪：**T+130.190s**，`2026-12-28 10:36:32.493237 UTC`。
- 第二輪：**T+125.001s**，`2026-12-28 10:58:55.422913 UTC`。
- GO表示應用路由切到Azure SQL；新應用連線、寫入與驗證在GO之後，不應把GO當成全部驗收完成。

## 可以操作什麼？

| 操作 | 行為 |
|---|---|
| 第一輪／第二輪 | 切換演練、事件集與GO；全程／切換階段的選擇會保留 |
| 全程總覽 | 共用0～142秒尺度，觀察copy、短交易與長交易的平行關係 |
| 放大切換階段 | 顯示長交易提交前1秒到提交後10秒 |
| 定位切換點 | 聚焦GO前後各4秒、選取GO證據；手機會把紅線捲到可見位置 |
| ＋／−、移動視窗 | 縮放及平移；GO離開視窗時會提示，頁首時間仍保留 |
| 點選時間條 | 查看完整區間的起訖、持續時間、UTC、兩個來源行號與原始JSON |
| 點選細刻線／菱形／事件清單 | 查看單點事件；明確標示「持續時間不適用」 |
| 搜尋與分頁 | 搜尋771筆紀錄內的事件、XID、LSN或文字，亦可只看目前視窗內事件 |
| 鍵盤 | Tab切換控制項與區間／里程碑，Enter或空白選取；原始事件可從按鈕清單選取 |

## 資料正確性與界線

原始資料與[既有時間模型](timeline/timeline-data.json)全部嵌入單一HTML。產製時會核對兩輪JSONL的SHA-256；瀏覽器測試再逐筆核對嵌入的紀錄與來源相同。點選原始行號會開啟固定commit `71196f2` 的GitHub證據，避免後續內容變更讓行號失準。

T+0沿用各輪環境確認事件；不從程式或Azure部署開始算。區間是觀測窗口，不代表每秒都忙碌；CDC包含等待。縮放時若只看到部分區間，標籤的「全窗」仍是整段長度，不是可見部分。

頁面本身不發出API／資料下載請求；外部證據連結才開GitHub。資料是合成lab紀錄，沒有新增遷移或production驗證。GO後缺少反向同步，不能據此直接切回來源。

## 重建與驗證

```sh
python scripts/timeline/build_interactive.py
python -m pip install -r scripts/timeline/test-requirements.txt
python -m playwright install chromium
python scripts/timeline/test_interactive.py
python scripts/timeline/refresh_manifest.py
```

也可用已安裝的Microsoft Edge執行測試：`python scripts/timeline/test_interactive.py --browser msedge`。`--screenshots <目錄>`會保存本機檢視截圖。

- [頁面模板](scripts/timeline/interactive.template.html)
- [產製程式](scripts/timeline/build_interactive.py)
- [真實瀏覽器測試](scripts/timeline/test_interactive.py)
- [本次測試結果](timeline/interactive-verification.json)

測試包括兩輪切換、GO標記、區間起訖與來源JSON、縮放、平移、搜尋、分頁、鍵盤、手機版與無遠端請求。這些是已測瀏覽器與尺寸的行為驗證，不保證所有瀏覽器完全相同。
