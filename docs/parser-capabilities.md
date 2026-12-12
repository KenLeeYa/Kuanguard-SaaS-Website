# Parser 能力與資料口徑

版本 `kuanguard-parsers/1.1.1`，2026-09-12。測試 fixture 均為合成資料；保留指定報表工具的 8 個來源相容性驗證，新增範本資料夾四種來源的網站匯入／下載與 Word 版面驗證；客戶來源及衍生成品未納入 Git。詳見 [格式驗證](VA_WVA_FORMAT_VALIDATION.md)。沒有掃描資產或外部服務請求。

| 服務 | 可匯入格式 | 實際能力與限制 |
| --- | --- | --- |
| VA | Nessus CSV | 必要欄位 Plugin ID、Host、Risk、Name；讀取 Port、Protocol、Description、Solution、CVE、Plugin Output。UTF-8/BOM。finding 列不代表整個資產已測完。 |
| VA | `.nessus` | `NessusClientData_v2/Report/ReportHost/ReportItem`；保存沒有 finding 的 ReportHost；HOST_START 與 HOST_END 證明該主機批次完成，明示 scan-status 失敗優先。沒有完整時間證據保留 insufficient。 |
| WVA | `all.csv` | 明確欄位 Issue ID、URL、Severity、Name，加 Method、Parameter、Description、Solution、Evidence。不是任意廠商 CSV 猜測映射。 |
| WVA | XML 映射及 AppScan 參照群組 | 保留 `XmlReport schemaVersion="kuanguard-appscan-1"`；新增 ReportTool v1.0.10 附帶來源的 `xml-report` direct reference groups。檢查 ID／參照完整性，保留資訊與未知風險；不從 URL 清單推論掃描完成。6 份 XML 已實測，但未宣稱所有 HCL／IBM 版本相容。 |
| VA／WVA | ReportTool normalized CSV | `plugin_id,name,severity,target` 加 port／protocol／description／solution；WVA 另支援 `Plugin,Plugin Name,Severity,TargetUrl`。舊工具已略過的來源紀錄無法從 CSV 還原，需回原始檔核對。 |
| SHC | JSON | `kuanguard.shc/1`、checklist_version、checks。保留通過、不通過、不適用、未檢測、證據不足；通過或失敗缺預期值、觀測值、證據或 reviewer 時降為證據不足。完整 coverage 需另外宣告。 |
| PT | JSON | `kuanguard.pt/1`，包含授權 reference、方法、時段、停止條件及人工發現。未 reviewed 或沒有 reviewer 不得建立核定 snapshot。 |
| SOURCE | SARIF JSON | SARIF 2.1.0，tool.driver/rules/results/locations/partialFingerprints、來源版本資訊。明示 covered_paths 加成功 invocation 才認定完成。停用規則、排除路徑與失敗 invocation 阻止修復判定。 |

檢測 parser 不接受 ZIP、原始碼壓縮包、HTML、可執行檔、Office 匯入或任意 Git URL。ProjectSetting.xlsx、SHC Excel、其他原生 AppScan profile 及 SCA/SBOM/Container/IaC 特定供應商格式尚未啟用。社交工程 rawdata XLSX 由獨立本機分析邊界處理，見 [工具整合](LOCAL_REPORT_INTEGRATION.md)。解析能力不是掃描器／OEM 授權證據。

Informational/None 保留來源但排除 Critical/High/Medium/Low 四級統計；缺失或不可識別的風險為 Unknown。沒有來源 CVSS/CVE/CWE/修補版本時不補造。種類數依來源方法和來源弱點 ID；實例數加入資產、port/protocol、位置及 method/parameter；受影響資產數另外計算。IP 正規化，IPv6 顯示 port 時使用中括號，不猜未知 port。

WVA 以未遮罩位置的 SHA256 參與去重，公開位置遮罩敏感 query 值及 URL userinfo。SARIF 有穩定 fingerprint 時可以跨行號位移匹配；沒有 fingerprint 時保留各個 line/column 實例，不因同檔同規則誤刪發現。檔名移動無穩定證據時不得自動判修復。

預定範圍、完成、未測、失敗、證據不足分開保留；新增資產不擴大原 scope 分母。SHC 合格率分母為全部適用檢核，包含未檢測與證據不足，另列證據覆蓋率。已通過或不適用檢核不算四級弱點。

同批多來源可透過 `build_snapshot(..., context={additional_sources:[...], source_precedence:"csv"})` 使用 CSV 優先，保存每個 source_hash、來源獨有實例及 severity/title/description/solution 差異。只有明定 `first` 才改用第一來源。沒有全域 SSL Plugin 排除，沒有歷史統計常數。

複測狀態為 new、persistent、verified_remediated、reappeared、not_covered、indeterminate。缺少發現只有在原資產完成、原規則/路徑覆蓋、scope_confirmed、相同 method 及個別驗證 evidence/reviewer_id 均成立才可標已驗證修復。

預設上限 10 MiB、20,000 findings、單欄 50,000 字元；既有批次匯入 API 仍限制 5 MB。本機 VA／WVA 草稿入口明示使用 64 MiB／30,000 列，僅該入口的 `.nessus` 證據欄可到 256 Ki 字元，其他欄位與預設不變；55,277,485-byte 真實檔案已經網站驗證。DTD/外部實體、active XML 節點、重複 JSON key、CSV 欄數錯誤及不支援 schema 均拒絕並清除部分輸出。相同實例的不同文字／CVE／證據以 source_variants 保留，metadata 同時列 raw_severity_counts 與 duplicate_rows。CSV/XLSX 防公式注入。實測見 parser 與 report_tool_integration 測試。
