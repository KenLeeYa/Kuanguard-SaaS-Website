# VA／WVA 網站匯入、產出與報告格式驗證

2026-09-16 瀏覽器補驗已通過：相同四份來源實際選檔、預覽與 ZIP 讀回，統計及全筆 CSV／XLSX fingerprint 一致；本次重新產製的四份 Word 共 170 頁已渲染，109 個不同頁面直接檢查，61 頁以本次 PNG hash 相等覆蓋。最大 Nessus 檔與 WVA CSV 另通過一般 Chrome 最終 ZIP 檔名儲存。此為新增瀏覽器證據，以下 9/12 渲染 hash 仍僅對應歷史產物，詳 [本次 QA 收據](evidence/report-browser-sea-qa-20260916.json)。

2026-09-12。本次接續既有本機平台，完成使用者提供的四種實際來源檔經網站匯入、預覽與報告下載，以及參照 `C:\Users\KY\Documents\範本` 的 Word 章節版型驗證。官網工作區、既有資料與正式部署保留；沒有重建專案或重跑全部 Phase。

## 使用方式

開啟 [本機報表工作台](http://127.0.0.1:3180/admin/reports)，使用已有專案授權的工程師、覆核者或 PM 登入。

1. 在「本機報表工具」選擇 VA／WVA 與授權專案。
2. VA 選擇 Nessus CSV 或 `.nessus`；WVA 選擇支援的 AppScan XML 或 `all.csv`。每次一檔，上限 64 MiB、30,000 來源列。
3. 可填報告抬頭、文件日期及預定資產。未填抬頭使用專案名稱；未填日期顯示「未填寫」。文件日期不是掃描日期。
4. 解析並預覽來源列數、去重實例、弱點種類、資訊／未知風險及覆蓋狀態。
5. 下載草稿 ZIP，內含 `report.docx`、`summary.xlsx`、`all.csv`、`source-variants.json`、`manifest.json`。來源、範圍或報告抬頭／日期變動後須重新預覽。

本次 `ProjectSetting_wva.xlsx`、`summary.xlsx` 與既有 DOCX 用於格式及數字對照，並非新增 VA／WVA Excel 或 Word 匯入格式。網站不接受模板路徑，不執行資料夾內的 BAT、PowerShell 或舊報表程式。

## 實際來源與跨檔核對

下表均為同一份來源經真實 Node BFF → API → PostgreSQL／Redis 的預覽與下載結果；不是只呼叫 parser 的離線示範。四級風險依序為嚴重／高／中／低，資訊與未知另外計算。

| 來源 | 大小（bytes） | 原始列 | 去重後全部紀錄 | 重複列 | 四級實例 | 資訊級 | 四級弱點種類 |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| VA `.nessus` | 55,277,485 | 21,929 | 21,754 | 175 | 75／47／1,730／266 | 19,636 | 101 |
| VA Nessus CSV | 32,969,713 | 22,128 | 21,754 | 374 | 75／47／1,730／266 | 19,636 | 101 |
| WVA AppScan XML | 1,086,090 | 105 | 105 | 0 | 0／7／72／12 | 14 | 12 |
| WVA `all.csv` | 2,370 | 4 | 4 | 0 | 0／0／2／2 | 0 | 4 |

四份來源的未知風險均為 0。VA 的 CSV 原始四級列數是 2,317；去重實例是 2,118，與 `.nessus` 相同。不同 CVE／證據保留於來源差異附件，不把它們算成新增弱點。兩個 VA 來源均包含 369 個資產，其中 258 個有四級風險；只有 `.nessus` 的主機開始／結束證據支持來源批次完成。CSV 未提供相同完成證據，維持「證據不足」。未申報預定範圍時不計算完成率。

**WVA XML 的 91 個四級實例與 `all.csv`／原 `summary.xlsx` 的 4 個實例不是同一份完整結果。** 原設定含風險篩選，CSV 也可能是人工選出的子集；僅憑同一網站名稱不能推定它們等價。系統逐檔呈現原有範圍，沒有拿 Excel 舊常數覆寫 XML。AppScan 的 `testTechnicalDescription` 在此來源為空，Word 如實顯示未提供來源說明；來源改善建議照實保留，沒有補造內容。

Word 的統計、Excel 總覽與明細、CSV 重算數字及 manifest 雜湊均相符。完整 HTTP 證據及各來源／DOCX SHA-256 見 [43 項網站檢查](evidence/assessment-format-http-20260912.json)。

## 範本章節版與 Office 驗證

新版本為 `kuanguard-va-wva-chapters/1.1`，參照 VA／WVA 範例的 A4、標楷體／Times New Roman、正文 14pt、章標題 16pt、封面 24pt、淺藍表頭與框線，提供封面、版本資訊、目次及六章：執行結果摘要說明、執行計畫、執行情形、結果建議、結論、附錄。

這是 KUANGUARD 原創章節版，並非原公司模板的逐位元套版或正式核定模板。已移除範本舊公司品牌、水印、聯絡人、固定案件事實及未有證據的工具／覆核宣稱；不沿用舊目錄頁碼。目次列章名，頁尾使用動態 PAGE。掃描器來源中的原文建議仍清楚標示為來源文字，這次驗證不代表逐項重驗其技術時效。

Word 完整列出四級風險說明與建議，長文可跨頁；完整資產、位置、連接埠、證據及資訊／未知明細置於 Excel／CSV。Excel 新增「弱點種類」頁，保留「風險總覽、資產覆蓋、弱點明細」。單格超過 32,767 字元時明示到 CSV 查閱，CSV 不截斷長證據。

| 網站下載的成品 | Microsoft Word 實際頁數 | 版面檢查 |
| --- | ---: | --- |
| VA `.nessus` 報告 | 69 | 全部頁面已檢視 |
| VA CSV 報告 | 69 | 10 個差異頁已檢視；另 59 頁 PNG 雜湊與已檢視的 VA `.nessus` 對應頁相同 |
| WVA XML 報告 | 22 | 全部頁面已檢視 |
| WVA CSV 報告 | 10 | 全部頁面已檢視 |

使用 Microsoft Word 16.0 唯讀開啟實際網站下載的 DOCX，停用巨集及開檔連結更新，更新欄位並輸出 PDF，關閉時不儲存 DOCX。再以 bundled Poppler 及文件套件 rasterizer 轉成 100 dpi PNG。涵蓋全部 170 頁，其中 111 個不同頁面直接檢視，59 頁以相同影像雜湊對照。未見文字裁切、缺字、表格覆蓋或頁尾碰撞；另檢查每頁 A4、六章與來源／分析 hash 的 PDF 文字。初次排版發現主題字型覆蓋中文指定字型及預設封面線條，已修正後重新下載、渲染最終四份成品。

[版面資格收據](evidence/assessment-format-layout-20260912.json) 綁定實際 DOCX、ZIP、Word PDF、頁面影像與實作檔 SHA-256。驗證成品只存於本機忽略目錄 `.local/template-validation/final`，未納入 Git 或正式檔案庫。PDF 是此次 QA 中間產物；目前網站下載仍為 DOCX／XLSX／CSV 等附件，沒有新增自動 Office 轉檔服務。

## 測試、容量與保留結果

- 66 項受影響 Python 測試通過：[JUnit](evidence/assessment-format-tests-20260912.xml)。最後字型修正後另重跑 3 項版型測試通過。涵蓋原解析器、權限、正式報告流程、不可變快照、長證據、N/A、公式注入及抬頭／日期綁定。
- 17 項前端契約測試、Next local production build／TypeScript、Ruff 通過；OpenAPI export/check 相符，共 251 paths。
- 真實網站 43 項檢查通過，含四種來源預覽／下載、來源統計、三格式數字、artifact hashes、no-store、權限回讀及變更抬頭後的 409。登入測試 session 已登出。
- 僅本機 assessment-draft 的兩個精確端點接受 92,000,000-byte JSON envelope；前端、BFF、Next local buffer 與 API 已對齊。其他 API 6 MB 與原批次匯入 5 MB 限制保留。Vercel／公開 surface 不開放本機大檔模式。
- 只有本機 `.nessus` 證據欄上限調整為 256 Ki 字元，已接受來源中 122,298 字元的證據；超限仍拒絕。預設 parser 10 MiB／20,000 筆／50,000 字元、XML DTD／外部實體防護與節點上限保留。
- [唯讀保留收據](evidence/assessment-format-preservation-20260912.json) 確認 15 個參考檔清單及 hash、102 張資料表、0011 revision、既有 5 個 report jobs／snapshots／publications、1 個 raw event、36 個報告物件及總雜湊皆不變。沒有 migration、seed 或覆寫既有報告。

本次範圍為本機網站匯入產出與指定樣本的 Office 版面驗證。伺服器 manifest 仍標示 `visual_review: not_performed_by_server`，因為一般下載流程不會執行 Office，不能把此批樣本的檢查外推為所有客戶報告都已覆核。既有管理政策限制下未執行瀏覽器互動／多尺寸 UI 驗收；沒有對外掃描、寄信、GitHub 推送或 Staging／Production 部署。

Phase 4／7 的本機報表能力已增量更新。正式模板核定、Office 服務化／字型與模板授權、正式發布覆核、其他服務供應商實接及七服務 Production 驗收仍依 [Phase 狀態](SECURITY_PHASE_STATUS.md) 接續，不因本次樣本通過而解除原 gate。
