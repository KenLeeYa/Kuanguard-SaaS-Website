# 本機報表工作台合成輸入

所有資料都是合成內容，使用文件保留 IP 與 `.example` 網域。

在 [本機報告頁](http://127.0.0.1:3180/admin/reports) 以內部授權角色登入，選擇自己的專案及服務：

- `synthetic-va.csv`：2 列 High 為同一實例、不同 CVE／證據，另有 1 列資訊級；結果應為 1 個 High、1 個 Informational，差異保留於 source-variants.json。
- `synthetic-wva.xml`：1 個 High，含來源說明／修補建議、敏感 query 遮罩與零發現資產；沒有任何完整掃描證明。
- `synthetic-social.xlsx`：1 個點閱事件，無時區時間以台北解讀；申報總人數填 2 時參考點閱比例為 0.5。
- `synthetic-sea-report.json`：由唯讀 SEA HEAD `f3e90201ebe5fd61350ffe32dc31d810a7f360ee` 的 `analyzeReport` 實際產生。內容與 XLSX 為相同合成事件；工作台會重新計算，不使用來源檔案中的既有比例。申報總人數仍需填 2。

草稿 ZIP 只提供本機預覽。流程、來源盤點及限制見 [整合分析](../../docs/LOCAL_REPORT_INTEGRATION.md)。
