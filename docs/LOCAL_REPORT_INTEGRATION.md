# VA／WVA 與社交工程工具整合（本機）

## 2026-09-16：原生 SEA 跨工作區聯動與瀏覽器 QA

基於 KuanGuard `db80d373e72158b660094a72a74946553a5f448f` 與 SEA `f3e90201ebe5fd61350ffe32dc31d810a7f360ee` 的既有工作樹增量，已改用 `Social-Email-Engineering/local-awareness-platform` 的原生報告。停用的 Gophish adapter 與設定已移除；舊 Gophish 來源僅留作歷史參考。

報表工作台選擇「社交工程結果」→ 授權專案 →「SEA 已授權報告」，可讀取由來源服務明確允許的 JSON artifact，再以 KuanGuard 既有解析器重算、預覽及下載草稿。來源介面限制一個 cell／tenant／project 及最多 100 個 report IDs，拒絕跨範圍存取；下載重新核對 artifact hash 及 analysis hash。空事件或超過 5,000 個事件／4 MiB 的報告目前拒絕，來源申報總人數不當成實際送達證據。

服務端設定見 `.env.example` 的 `AWARENESS_BRIDGE_*`。SEA 對應設定、啟用與撤銷方式見另一工作區 `local-awareness-platform/docs/kuanguard-report-bridge.md`。僅支援本機 loopback development/test，沒有新增 schema、共用 DB／登入、活動寄送或正式發布；完整 SaaS cell 服務身分及寄信事件對帳仍屬 ENG-01。

本次本機瀏覽器 QA 已通過，詳 [瀏覽器與聯動收據](evidence/report-browser-sea-qa-20260916.json)。重啟後補齊原先受工具檔案權限阻擋的三個案例：四份 VA／WVA 真實檔案選取、解析及 ZIP 讀回；SEA rawdata XLSX 實際匯入、三格式產出；新 SEA 報告授權後由 KuanGuard 預覽及下載。六份 Excel 已由 Microsoft Excel 唯讀開啟，六份 Word 重新渲染共 173 頁；112 個不同頁面直接檢查，61 頁與本次已檢查頁面的 PNG hash 相同。未將歷史產物當作本次下載證據。

一般 Chrome 已實際儲存最大 55 MB Nessus 來源的 ZIP、WVA CSV ZIP，以及 SEA JSON／DOCX／XLSX。工具的隔離瀏覽器會留下完整 `.tmp` 下載；這些檔案已依預覽 hash／manifest 核對，另以一般 Chrome 補驗正式檔名。DevTools 二進位回應匯出可能為空或已被快取淘汰，不以「Saved」訊息或 HTTP 200 代替檔案驗證。新 SEA 預覽於 390px 畫面無水平溢位且可操作下載。

本輪同時確認 Codex 重啟已改用完整內附 runtime；Docker 4.88.1 的兩處殘留 socket 目錄經保留、重建後恢復 Engine 29.7.2，原 PostgreSQL／Redis 健康。102 表、既有報告與 36 個物件、15 個範本均保留，沒有重設 Docker、修改 VHD、重建專案或重新 seed。報告仍為未覆核本機草稿，完整寄信／正式模板／Production 驗收不在本次通過範圍。下面 9/11、9/12 段落保留為當時紀錄。


2026-09-12 更新：VA／WVA 已擴充為 64 MiB 的範本章節版，四種真實來源經網站下載與 Microsoft Word 版面驗證通過。最新操作、統計差異與限制見 [VA／WVA 格式驗證](VA_WVA_FORMAT_VALIDATION.md)；以下保留 2026-09-11 的工具與 SEA 分析。

2026-09-11；增量基準 `b9f3dd40b7cae8a0e580ad5220db219fcece1dfb`。本次新增本機報表工作台與來源轉接，沒有重新建立專案、修改 schema、重新 seed、推送 GitHub 或更動正式部署。官網樣式仍由原網站工作區負責。

## 結論與可操作入口

可以整合報告處理能力。已在 `http://127.0.0.1:3180/admin/reports` 的「本機報表工具」接通下列流程：登入具專案授權的工程師／覆核者／PM → 選擇 VA、WVA 或社交工程 → 上傳 → 預覽統計及資料品質 → 下載草稿 ZIP。

| 工具 | 本輪完成的整合 | 仍保留的界線 |
| --- | --- | --- |
| VA_WVA_Integrated_ReportTool_v1.0.10 | Nessus CSV／.nessus、AppScan 參照群組 XML、舊 WVA CSV 及工具 normalized CSV；自動產製原創 KUANGUARD DOCX、XLSX、CSV、來源差異 JSON、manifest | 沒有直接執行原工具 main.py、批次檔、ProjectSetting.xlsx 的路徑指令或沿用第三方品牌模板；PDF／PPTX 仍屬既有核定合成報告流程 |
| local-awareness-platform 0.7.0 | 接受其實際 `analyzeReport` 產生的 schemaVersion 2.0 JSON，以及相同的十欄 rawdata XLSX；重算統計並產製 DOCX／XLSX／JSON／manifest | 不匯入其 SQLite、使用者／session、郵件憑證或寄送 worker；沒有啟用實寄 |
| social-email-reporting-mvp | 同一十欄 rawdata 格式可由工作台直接處理 | 不需把該專案的 Node server、artifact-tool 或 node_modules 連結搬入 KUANGUARD |
| cn-security-awareness-platform | 唯讀核對 Gophish 衍生架構及安全界線 | 不作為 KUANGUARD 主架構；現有 Gophish adapter 仍是停用參考入口 |

這是可執行的本機草稿流程。草稿不是核定報告，不會建立 publication、消耗服務額度、寄送郵件、修改活動或匯入收件人。來源與產物在請求記憶體內處理；資料庫只新增目前專案的操作稽核與 hash。下載後的檔案由操作者依案件政策保管。

## 來源工具分析

分析目錄為使用者指定的 `VA_WVA_Integrated_ReportTool_v1.0.10`。唯讀盤點、結構驗證及 hash 收據見 [來源檢查](evidence/report-tool-source-inspection-20260911.json)。原始碼、設定、客戶輸入、模板及既有輸出保留原位；實際客戶報告只在記憶體產製相容性驗證，未寫進本專案或測試樣本。

原工具將 config／parser／ReportData／Word renderer／Excel exporter 分開，適合抽出格式契約。它使用 python-docx、pandas、openpyxl、lxml，沒有原生 PDF／PPTX 產製。KUANGUARD 已有 Python Office 依賴，因此本輪以原有依賴實作受限制的資料轉接及原創版型，無需加入 pandas 或執行外部工具程序。

不能直接接上原程式的原因：

- AppScan parser 使用 `recover=True, huge_tree=True`，不適合作為網站上傳邊界。本輪使用 defusedxml，拒絕 DTD／實體／主動 XML，並檢查重複群組、重複 ID、斷裂 reference，失敗不回部分結果。
- 原工具略過資訊／未知風險；本輪保留兩者，並支援這批來源的「參考資訊」。未知標籤不猜成 Low。
- 原工具依 Excel 設定決定輸入、輸出、模板路徑；網站不接受使用者控制的本機路徑或任意模板執行。
- 原模板保留舊公司固定文字，VA renderer 還會套用模板文字及推導中文建議。本輪不替來源猜測弱點說明／修補建議，也不將原模板改名後當成 KUANGUARD 已核准模板。
- AppScan 的 URL 清單與 issue 清單只證明來源有列出資產，不能推論掃描已完整完成。HTTP variant 仍須從原始工具核對，沒有啟動掃描、瀏覽目標或重播 HTTP 請求。

已唯讀測試 6 份 AppScan XML、1 份 WVA CSV、1 份約 33 MB 的 VA CSV，均完成本機草稿產製。AppScan 相容聲明限本次觀測到的 `xml-report` reference-group profile，沒有推論所有 HCL／IBM 版本均相容。

### VA 統計差異需保留

原始 VA CSV 有 22,128 列；同一 asset／plugin／port／protocol 出現 374 筆重複列。其中 199 列有不同 CVE、174 列有不同證據、1 列為完整相同的 normalized 紀錄。轉接後保留 21,754 個實例，差異文字／CVE／證據保留於 `source-variants.json`，不默默遺失。

| 嚴重度 | 原始列數（舊工具口徑） | 去重實例數 |
| --- | ---: | ---: |
| Critical | 75 | 75 |
| High | 74 | 47 |
| Medium | 1,894 | 1,730 |
| Low | 274 | 266 |
| 四級合計 | 2,317 | 2,118 |
| Informational | 19,811 | 19,636 |

Word、Excel、manifest 同時標示來源列數、重複列數及實例口徑。既有核定報告的 CSV 也保留 `source_variants`。Excel 單格超過 32,767 字元時明示完整內容位於 CSV，避免 openpyxl 默默截斷。

## 社交工程報表契約

核對的主要來源為 `Social-Email-Engineering/local-awareness-platform`，HEAD `f3e90201ebe5fd61350ffe32dc31d810a7f360ee`。其 `src/application/report-service.ts`、`src/domain/report-analysis.ts` 提供匯入／統計／報告邊界。本輪沒有修改該專案。

XLSX 在 `rawdata` 工作表或唯一工作表的前 20 列尋找十個表頭：`部群、部門、受測人、E-mail、郵件主旨、附件檔名、存取日期、動作、來源IP、Agent`。拒絕公式、巨集、外部關聯、DTD、異常壓縮比、超量儲存格或檔案。

SEA JSON 接受 `schemaVersion: "2.0"` 及 `events`；不採信檔案內的 metrics、aggregate、targetCount、投遞結論，全部從事件重算。分母由操作者另行申報，僅提供參考比例；沒有分母時留空，沒有 DSN 證據時不宣稱送達。

相較 SEA 原計算，本輪將完全重複列、無效 Email／時間排除行為統計，仍保留在 Excel 稽核頁。疑似自動事件保留但排除人員行為數；unknown 仍可能是自動流量，報告明示這項限制。無時區時間以 Asia/Taipei 解讀並計入品質欄。Word／JSON 不輸出事件或人員明細；Excel 含 Email／來源 IP／Agent，只有授權內部角色能產製。分類名稱或使用者輸入仍可能自行帶入敏感文字，需在對外使用前人工覆核。

## 完整寄信服務如何接續合併

適合採「KUANGUARD 管理及帳務 + SEA 隔離執行單元」的服務組合。現有 SEA 具有 session／RBAC、maker-checker、模板安全審核、名單快照、pickup／SMTP TLS、暫停／取消／緊急停止、事件分類及報表。這些不是目前 KUANGUARD 已實接的 provider。

```mermaid
flowchart LR
  U[KUANGUARD 授權內部工作台] --> P[受限制解析與同一分析快照]
  V[VA／WVA 來源結果] --> P
  S[SEA JSON／rawdata XLSX] --> P
  P --> D[未覆核 DOCX／XLSX／明細 ZIP]
  K[KUANGUARD 活動／額度／專案授權] -. 待建服務契約 .-> C[每租戶 SEA 隔離執行單元]
  C -. 待驗證事件與對帳 .-> K
```

接續工程需要明確的 tenant→cell 映射、不同人的 manifest 核准、每 cell 專用 DB／vault／pickup／報告／備份、短效服務身分及撤銷、白名單收件網域、投遞前核准 digest、provider 回執及冪等事件、unknown 不重寄、緊急停止與額度對帳。不可直接合併兩套 DB／登入或用一個共用 Gophish account 代替租戶隔離。本輪只接報告資料契約，沒有將投遞骨架標成完成。

## 容量、操作與驗證

- 本機 VA／WVA：每檔 64 MiB、30,000 來源列；社交工程：4 MiB、5,000 事件。一次一檔；不自動合併不同案件。
- 只有精確的 `/internal/assessment-drafts/preview` 與 `/download` 在 local 環境接受 92 MB JSON envelope；其餘 API 保持 6 MB。Next.js local build 的 proxy buffer 相應調整，Vercel／公開部署沒有此放寬。
- 產製一次只允許一個請求進入；每個來源 IP 每分鐘最多 12 次解析／下載。不建立外部工作程序，下載重算並驗證 analysis hash，來源／分母／範圍／專案名稱／報告抬頭或日期變更需重新預覽。
- 原有五格式核定報告、覆核、不可變 publication、worker、租戶 RLS 與服務額度繼續保留；草稿無法送入原正式 `generate_bundle`。
- 本機建置需先停止已驗明身分的網站程序，再於 `apps/web` 執行 PowerShell `$env:DEPLOYMENT_SURFACE='local'`、`npm run build`；以相同 local 環境啟動。勿對其他工作區或仍 serving 的 `.next/standalone` 做刪除。

資料保留：[唯讀核對收據](evidence/report-integration-preservation-20260911.json)確認既有 102 表、0011 revision 與 36 個報告物件保留，物件內容 hash 未變；SEA 原工作區保持乾淨。

驗證收據：[Python 回歸](evidence/report-integration-tests-20260911.xml)、[實際網站 BFF HTTP](evidence/report-integration-http-20260911.json)。合成輸入位於 [samples/report-integration](../samples/report-integration/README.md)。建置／TypeScript／前端契約測試通過；實際報告以 Office ZIP 結構、DOCX／XLSX 重開、跨檔統計及 SHA-256 核對。此段為 2026-09-11 證據，當時未驗收瀏覽器互動／畫面及 Office 全頁版面；2026-09-12 的四份 VA／WVA Word 實際渲染與全部頁面檢查另見新版驗證紀錄。瀏覽器互動仍未驗收。

正式模板權利與核定、其他樣本／正式轉檔服務的 Office QA，以及完整 SEA 寄信服務實接仍是後續條件；本次四份 VA／WVA 章節版通過不代表全部模板已核准。本輪僅更新 Phase 4、7 的部分能力，未將全部 Phase 或七服務 Production gate 標為完成。
