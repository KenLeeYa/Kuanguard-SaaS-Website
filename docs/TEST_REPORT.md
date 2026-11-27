# Partner increment 驗證報告 — 2026-09-10

2026-09-12 VA／WVA 增量：66 項受影響 Python、17 項前端測試、Next local build／TypeScript、Ruff、OpenAPI 251 paths 通過；43 項真實網站 HTTP 核對通過。Word 實際渲染四份成品共 170 頁，111 個不同頁面已檢視，另 59 頁與已檢視頁的 PNG hash 相同。最新 [格式驗證與收據](VA_WVA_FORMAT_VALIDATION.md)；以下歷史測試不重複加總。

2026-09-11 本機報表整合：63 項受影響 Python 測試、17 項前端契約測試、TypeScript／Next local production build 通過；23 項實際網站 HTTP 檢查包含 VA、WVA、rawdata XLSX、真正 SEA engine 產生的合成 JSON，以及約 33 MB VA 檔案的 BFF 上傳／下載。詳 [整合分析與收據](LOCAL_REPORT_INTEGRATION.md)。既有 36 個報告物件保留，不對真實來源輸出落盤；未作瀏覽器或 Office 全頁視覺驗收。

後續資安架構增量：89 項不同測試通過（88 項回歸加 1 項新代理邊界檢查；runtime 專項共 14 項），20 項真實 Node→API→PostgreSQL／Redis HTTP 檢查、Ruff 與 OpenAPI 247 paths 通過。新 API／worker 共用映像 non-root／network-none smoke 與來源 hash 相符。詳 [SECURITY_PHASE_STATUS](SECURITY_PHASE_STATUS.md) 的收據索引；官網樣式、schema 與既有 worker 保留。下表保留原 Partner 增量驗證，不將歷史測試重算為本輪結果。

| 驗證 | 結果／證據 |
| --- | --- |
| Python 全套 | 250 passed、45 subtests passed；2 個既有第三方 deprecation warnings；[JUnit](evidence/partner-tests-20260910.xml) |
| 新增 backend cases | Partner isolation／delegation／credits／branding/domain；OIDC／HMAC；PostgreSQL FORCE RLS 與並行分配 |
| Ruff | backend/scripts/tests passed |
| OpenAPI | 246 paths，export/check 相符 |
| 前端 | 13 tests passed；TypeScript passed；Next production build passed |
| 真實 HTTP | 91 項：官網 17 routes、canonical、headers、static assets、BFF、角色／委派、中央登入與 replay；重啟最新 API 後 [receipt](evidence/partner-http-final-20260910.json) |
| Migration rehearsal | 新 restore DB 先演練，再套本機；[rehearse](evidence/partner-migration-rehearse.json)／[apply](evidence/partner-migration-apply.json) |
| 資料保留 | 80 → 102 tables；原 811 筆逐列 hash 不變；seed 後當時為 873 筆 |

實際 HTTP 曾發現 Node fetch 不會按自訂 Host 轉送，現以 mandatory BFF HMAC 與 shared secret 修復。HTTP 驗證證明 PENDING 三傑及未知 Host 回 404，偽造 X-Forwarded-Host 不會啟用網域。前端 contract tests 同時驗證缺 key fail-closed、固定 API origin 與精確 path/query 簽章。

PostgreSQL 使用 NOBYPASSRLS application role，驗證 tenant scope reset、同一 Partner 12 次並行分配只接受可用的 5 筆、來源 5 → 0，目的客戶共 5，receipt/audit 不可 UPDATE/DELETE。這些測試只新增合成 tenant，完成後歸檔；不清空既有資料。

OIDC 測試使用合成 RSA keys 與 provider transport，覆蓋 state、PKCE、nonce、issuer、audience、到期及 code/binding replay。真實 HTTP 在 Node→Python→PostgreSQL 上使用 development identity completion，沒有呼叫正式 IdP。Partner 角色與客戶權利測試不等於正式外部合作验收。

四個 Docker image 均以 non-root UID 10001、network-none、無來源 DB／object mount 進行 smoke，含 public surface 的 admin 拒絕與未配置 BFF fail-closed。最終 raw source binding 見 [images](../infra/evidence/partner-images-final-20260910.json)。收尾只恢復四個舊檔未修改行的原 newline bytes，前後語意內容一致，避免無關整檔 diff；映像依最終 bytes 重建。

新增完整 backup/restore：102 tables、1,087 rows、36 objects／1,165,681 bytes；table native-JSON checksum 與來源／備份／還原物件 SHA256 全部一致。Manifest `681a9f6316c406ee9024c2afb0b4f1e718eaf1d2f3f12cf69f769dbfa964825c`，保留並重新驗證先前三份備份。見 [backup receipt](../infra/evidence/backup-restore-partner-final-20260910.json) 與 [table comparison](../infra/evidence/backup-restore-partner-final-table-comparison-20260910.json)。備份後的 HTTP 登入驗收另新增／撤銷合成 session，不改業務資料；backup 筆數代表其停寫時間點。

舊 v1.1 receipt 保留為基線，不作為這次變更完成的證據。GitHub CI 狀態以該提交的 Actions 為準。

限制：管理政策拒絕 CUA browser automation，未繞過；因此沒有 desktop/tablet/mobile 視覺、完整鍵盤／focus、a11y browser、錄影及真實 IdP/device/TLS E2E 的通過宣稱。Responsive CSS、labels、focus/reduced-motion 與既有文字配色 contract 已檢查，但仍須在允許的互動瀏覽器中驗收。外部 Staging/Production、金流、外送、SSO、寄信、報告公司核准模板／字型及 DR RPO/RTO 尚未核定。


## 2026-09-16：瀏覽器 QA 與原生 SEA 報告連接

受影響的 Python 報表／版型／橋接測試 26 項、前端測試 23 項、SEA verify:ci 34 項通過；兩端型別／建置、Ruff、254-path OpenAPI 與 diff check 通過。SEA CI 依既有規則排除需 proprietary runtime 的 full-pilot，沒有宣稱已做完整寄信或 Production 驗收。

真實瀏覽器原 9 個案例涵蓋登入、客戶角色拒絕、空授權清單、SEA 斷線恢復、合成報告預覽、下載回應及 390px／1440px 版面。發現並修正「重試」在 form 內意外 submit 的缺陷，附先失敗後成功的回歸。重啟後核對兩端程式 hash 與既有建置相同，接續未完成的檔案案例，沒有重跑全部 Phase。

原 3 個必要 blocked 案例現已補齊：四份真實 VA／WVA 範本由瀏覽器匯入、預覽及產製；SEA 合成 rawdata XLSX 實際匯入產生 JSON／DOCX／XLSX，並以新產物完成跨系統聯動；實際 ZIP 讀回通過 CRC／成員 SHA-256／來源 hash／CSV 與 XLSX 全部 fingerprint 及統計核對。六份 Excel 已由 Microsoft Excel 16.0 唯讀開啟；六份 Word 由 Microsoft Word 16.0 渲染共 173 頁，112 個不同頁面檢查加 61 個相同 PNG hash 頁面覆蓋全部頁數。

新增 Codex 重啟、Docker 非破壞恢復、一般 Chrome 最終檔名下載／新 SEA 手機預覽案例，收據共 15 passed、0 failed、0 blocked。一般 Chrome 的 55 MB Nessus 與 WVA CSV ZIP、SEA 三種報表都已實際儲存並開啟；隔離瀏覽器 `.tmp` 與 DevTools 二進位回應匯出的限制另行保留。整體狀態為 LOCAL_BROWSER_QA_PASSED，僅限本機報告範圍。102 表、既有報告 jobs／snapshots／publications、36 個物件 hash 及 15 個範本檔保持不變，未重新 seed、migration、掃描、推送或部署。

本次版本／環境／各案結果見 [QA 收據](evidence/report-browser-sea-qa-20260916.json)；完整 SEA 寄信 cell／provider、核准模板及其他 Phase 缺口仍依 SECURITY_PHASE_STATUS 追蹤，不因本機 QA 通過而宣稱上線。
