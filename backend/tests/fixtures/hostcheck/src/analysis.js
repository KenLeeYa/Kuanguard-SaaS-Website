import { lstat, mkdir, readFile, readdir, stat, writeFile } from "node:fs/promises"
import path from "node:path"
import { sha256 } from "./artifacts.js"
import { extractTargetProductInventory } from "./software-inventory.js"

const severityOrder = Object.freeze({ high: 0, medium: 1, low: 2, informational: 3 })
const severityLabels = Object.freeze({ high: "高", medium: "中", low: "低", informational: "資訊" })

function csvValue(value) {
  let text = typeof value === "object" && value !== null ? JSON.stringify(value) : String(value ?? "")
  if (/^[=+\-@\t\r]/u.test(text)) text = `'${text}`
  return `"${text.replaceAll('"', '""')}"`
}

function renderCsv(headers, rows) {
  return `\uFEFF${headers.map(csvValue).join(",")}\r\n${rows.map(row => headers.map(header => csvValue(row[header])).join(",")).join("\r\n")}\r\n`
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;")
}

function markdownCell(value) {
  return String(value ?? "").replaceAll("|", "\\|").replaceAll(/\r?\n/gu, " ")
}

function percent(numerator, denominator) {
  return denominator === 0 ? 0 : Number(((numerator / denominator) * 100).toFixed(1))
}

function addQualityIssue(issues, code, severity, runId, message, recommendation) {
  issues.push({ code, severity, runId, message, recommendation })
}

function normalizedAssetId(report) {
  if (report.engagement.assetId !== "AUTO") return report.engagement.assetId
  if (typeof report.host.computerName === "string" && report.host.computerName.length > 0) return report.host.computerName
  return `run-${report.runId}`
}

function compareFindings(left, right) {
  return severityOrder[left.severity] - severityOrder[right.severity] ||
    left.ruleId.localeCompare(right.ruleId) ||
    left.assetId.localeCompare(right.assetId)
}

function buildRemediations(findings) {
  const groups = new Map()
  for (const finding of findings) {
    const key = `${finding.rulePackId}|${finding.rulePackVersion}|${finding.ruleId}`
    if (!groups.has(key)) {
      groups.set(key, {
        ruleId: finding.ruleId,
        rulePackId: finding.rulePackId,
        rulePackVersion: finding.rulePackVersion,
        rulePackSha256: finding.rulePackSha256,
        severity: finding.severity,
        priority: { high: "P1", medium: "P2", low: "P3", informational: "P4" }[finding.severity],
        category: finding.category,
        title: finding.title,
        recommendation: finding.recommendation,
        impactedAssets: new Set(),
        runIds: new Set(),
        occurrenceCount: 0,
        owner: "",
        targetDate: "",
        status: "待確認",
        verificationCriteria: "完成改善後重新執行對應規則，並由分析師覆核新證據。"
      })
    }
    const group = groups.get(key)
    group.impactedAssets.add(finding.assetId)
    group.runIds.add(finding.runId)
    group.occurrenceCount += 1
  }
  return [...groups.values()].map(group => ({
    ...group,
    impactedAssetCount: group.impactedAssets.size,
    impactedAssets: [...group.impactedAssets].sort().join("; "),
    runIds: [...group.runIds].sort().join("; ")
  })).sort((left, right) =>
    severityOrder[left.severity] - severityOrder[right.severity] ||
    right.impactedAssetCount - left.impactedAssetCount ||
    left.ruleId.localeCompare(right.ruleId)
  )
}

export function buildCaseAnalysis(loadedInputs, clock = () => new Date()) {
  if (!Array.isArray(loadedInputs) || loadedInputs.length < 1 || loadedInputs.length > 200) {
    throw new Error("Case analysis requires 1 to 200 validated inputs")
  }
  const engagementIds = new Set(loadedInputs.map(item => item.report.engagement.engagementId))
  if (engagementIds.size !== 1) throw new Error("Case analysis cannot mix engagements")
  const inputAssetIds = loadedInputs.map(item => normalizedAssetId(item.report))
  if (new Set(inputAssetIds).size !== inputAssetIds.length) {
    throw new Error("Case analysis accepts only one run per asset")
  }
  const totalFindings = loadedInputs.reduce((sum, item) => sum + item.report.findings.length, 0)
  const totalCoverageItems = loadedInputs.reduce((sum, item) => sum + item.report.ruleCoverage.items.length, 0)
  if (totalFindings > 100000 || totalCoverageItems > 500000) throw new Error("Case analysis exceeds the bounded record limit")

  const assets = []
  const findings = []
  const coverage = []
  const productInventory = []
  const legacyAdapters = []
  const dataQuality = []
  const limitations = new Set()
  const evidenceIndex = []

  for (const item of loadedInputs) {
    const { report } = item
    const assetId = normalizedAssetId(report)
    const hostId = typeof report.host.computerName === "string" ? report.host.computerName : "unknown"
    const updateFacts = report.facts.updates && typeof report.facts.updates === "object"
      ? report.facts.updates
      : {}
    const updateService = updateFacts.service && typeof updateFacts.service === "object"
      ? updateFacts.service
      : {}
    const targetProducts = extractTargetProductInventory(report.facts)
    if (productInventory.length + targetProducts.length > 100000) {
      throw new Error("Case analysis exceeds the target product inventory limit")
    }
    for (const product of targetProducts) {
      productInventory.push({ runId: report.runId, assetId, hostId, ...product })
      if (!product.version) {
        addQualityIssue(dataQuality, "TARGET_PRODUCT_VERSION_MISSING", "low", report.runId,
          `資產 ${assetId} 的 ${product.productName} 未取得版本。`,
          "以核准方式人工核對產品版本，並確認該產品是否仍受供應商支援。")
      }
    }
    const legacyFacts = report.facts.legacy && typeof report.facts.legacy === "object"
      ? report.facts.legacy
      : null
    if (legacyFacts) {
      if (legacyFacts.rawOutputPersisted !== false) {
        addQualityIssue(dataQuality, "LEGACY_RAW_OUTPUT_POLICY_UNKNOWN", "high", report.runId,
          `資產 ${assetId} 的 Legacy Adapter 未證明 raw output 未落盤。`,
          "停止把此資料當成商用證據，改用 HostCheck 0.4.0 受治理 adapter 重新收集。")
      }
      const adapterFacts = legacyFacts.adapters && typeof legacyFacts.adapters === "object"
        ? Object.entries(legacyFacts.adapters)
        : []
      if (legacyAdapters.length + adapterFacts.length > 2000) {
        throw new Error("Case analysis exceeds the legacy adapter record limit")
      }
      for (const [adapterId, adapter] of adapterFacts) {
        if (!adapter || typeof adapter !== "object") continue
        legacyAdapters.push({
          runId: report.runId,
          assetId,
          hostId,
          adapterId,
          status: adapter.status ?? "unknown",
          binaryVersion: adapter.binaryVersion ?? "",
          approvedSha256: adapter.approvedSha256 ?? "",
          parserVersion: adapter.parserVersion ?? "",
          errorCategory: adapter.errorCategory ?? "",
          stdoutBytes: adapter.stdoutBytes ?? 0,
          stderrBytes: adapter.stderrBytes ?? 0,
          stdoutSha256: adapter.stdoutSha256 ?? "",
          stderrSha256: adapter.stderrSha256 ?? "",
          lineCount: adapter.lineCount ?? 0,
          nonEmptyLineCount: adapter.nonEmptyLineCount ?? 0,
          recordCount: adapter.recordCount ?? 0,
          processCount: adapter.processCount ?? 0,
          handleCount: adapter.handleCount ?? 0,
          moduleCount: adapter.moduleCount ?? 0
        })
      }
    }
    const failedCollectors = report.collectors.filter(collector => collector.status === "failed")
    const derivedCoverage = {
      passed: report.ruleCoverage.items.filter(entry => entry.disposition === "passed").length,
      findings: report.ruleCoverage.items.filter(entry => entry.disposition === "finding").length,
      notEvaluated: report.ruleCoverage.items.filter(entry => entry.disposition === "not-evaluated").length
    }
    const summaryMatches = ["passed", "findings", "notEvaluated"].every(key =>
      derivedCoverage[key] === report.ruleCoverage.summary[key]
    )

    if (report.status === "partial") {
      addQualityIssue(dataQuality, "PARTIAL_RUN", "high", report.runId,
        `資產 ${assetId} 的掃描狀態為 partial。`, "修復失敗收集器並建立新的 run；在此之前不得視為完整健診。")
    }
    if (report.status === "completed" && failedCollectors.length > 0) {
      addQualityIssue(dataQuality, "RUN_STATUS_MISMATCH", "high", report.runId,
        `資產 ${assetId} 標示 completed，但仍有失敗收集器。`, "重新產生來源報告並查明狀態計算或資料轉換錯誤。")
    }
    if (report.collectors.length === 0) {
      addQualityIssue(dataQuality, "NO_COLLECTORS", "high", report.runId,
        `資產 ${assetId} 沒有 collector 結果。`, "此報告不能作為主機健診證據，應重新執行核准的收集計畫。")
    }
    for (const collector of failedCollectors) {
      addQualityIssue(dataQuality, "COLLECTOR_FAILED", "high", report.runId,
        `資產 ${assetId} 的 ${collector.id} 收集器失敗。`, "查明權限、相容性或逾時原因，並記錄人工替代查核。")
    }
    if (derivedCoverage.notEvaluated > 0) {
      addQualityIssue(dataQuality, "RULES_NOT_EVALUATED", "medium", report.runId,
        `資產 ${assetId} 有 ${derivedCoverage.notEvaluated} 條規則未評估。`, "逐條確認缺少 facts、平台不適用或收集失敗，不能當作通過。")
    }
    if (report.ruleCoverage.items.length === 0) {
      addQualityIssue(dataQuality, "NO_RULE_COVERAGE", "high", report.runId,
        `資產 ${assetId} 沒有規則覆蓋資料。`, "套用核准規則包或明確記錄全部人工查核項目。")
    }
    if (!summaryMatches) {
      addQualityIssue(dataQuality, "COVERAGE_SUMMARY_MISMATCH", "high", report.runId,
        `資產 ${assetId} 的 coverage summary 與 items 不一致。`, "以 items 為準並重新產生來源報告；調查資料是否被錯誤轉換。")
    }
    if (report.privacy.pseudonymsStableAcrossRuns === false) {
      addQualityIssue(dataQuality, "UNSTABLE_PSEUDONYMS", "low", report.runId,
        `資產 ${assetId} 未使用跨次穩定的匿名 key。`, "如需複測趨勢，使用案件專屬 HOSTCHECK_PSEUDONYM_KEY。")
    }
    if (report.engagement.assetId === "AUTO") {
      addQualityIssue(dataQuality, "AUTO_ASSET_ID", "medium", report.runId,
        `Run ${report.runId} 未綁定正式資產 ID。`, "在正式報告前對應 CMDB／核准資產清單。")
    }
    if (item.integrity.innerManifest !== "verified") {
      addQualityIssue(dataQuality, "UNVERIFIED_INPUT", "high", report.runId,
        `來源 ${item.source.name} 沒有可驗證的內層 manifest。`, "正式案件應分析完整加密或已驗證的 run directory。")
    }
    if (item.integrity.encrypted && item.integrity.outerReceipt !== "verified") {
      addQualityIssue(dataQuality, "RECEIPT_NOT_VERIFIED", "medium", report.runId,
        `來源 ${item.source.name} 沒有外層 receipt 驗證。`, "取得完整 run directory 並核對移交 hash/custody。")
    }

    const counts = { high: 0, medium: 0, low: 0, informational: 0 }
    const coverageFindingKeys = new Set(report.ruleCoverage.items
      .filter(entry => entry.disposition === "finding")
      .map(entry => `${entry.rulePackId}|${entry.rulePackVersion ?? ""}|${entry.ruleId}`))
    const missingDigestPacks = new Set()
    for (const finding of report.findings) {
      counts[finding.severity] += 1
      findings.push({
        runId: report.runId,
        assetId,
        hostId,
        ruleId: finding.id,
        rulePackId: finding.rulePack.id,
        rulePackVersion: finding.rulePack.version,
        rulePackSha256: finding.rulePack.sha256 ?? "",
        severity: finding.severity,
        severityLabel: severityLabels[finding.severity],
        category: finding.category,
        title: finding.title,
        description: finding.description,
        recommendation: finding.recommendation,
        evidence: finding.evidence ?? []
      })
      const findingCoverageKey = `${finding.rulePack.id}|${finding.rulePack.version}|${finding.id}`
      if (!coverageFindingKeys.has(findingCoverageKey)) {
        addQualityIssue(dataQuality, "FINDING_COVERAGE_MISMATCH", "high", report.runId,
          `Finding ${finding.id} 沒有對應的 finding coverage。`, "重新產生來源報告並核對 rule pack/version。")
      }
      if (!finding.rulePack.sha256) missingDigestPacks.add(`${finding.rulePack.id}|${finding.rulePack.version}`)
    }
    for (const entry of report.ruleCoverage.items) {
      coverage.push({
        runId: report.runId,
        assetId,
        ruleId: entry.ruleId,
        rulePackId: entry.rulePackId,
        rulePackVersion: entry.rulePackVersion ?? "",
        rulePackSha256: entry.rulePackSha256 ?? "",
        disposition: entry.disposition
      })
      if (!entry.rulePackSha256) missingDigestPacks.add(`${entry.rulePackId}|${entry.rulePackVersion ?? "unknown"}`)
    }
    for (const pack of missingDigestPacks) {
      addQualityIssue(dataQuality, "RULE_PACK_DIGEST_MISSING", "medium", report.runId,
        `規則包 ${pack} 沒有 SHA-256 追溯資料。`, "使用已核准且有版本、雜湊與 reviewer receipt 的規則包。")
    }
    for (const limitation of report.limitations) limitations.add(limitation)

    assets.push({
      runId: report.runId,
      generatedAt: report.generatedAt,
      assetId,
      hostId,
      status: report.status,
      profile: report.profile,
      productVersion: report.product.version,
      collectorsCompleted: report.collectors.length - failedCollectors.length,
      collectorsFailed: failedCollectors.length,
      findingsHigh: counts.high,
      findingsMedium: counts.medium,
      findingsLow: counts.low,
      findingsInformational: counts.informational,
      coveragePassed: derivedCoverage.passed,
      coverageFindings: derivedCoverage.findings,
      coverageNotEvaluated: derivedCoverage.notEvaluated,
      coverageEvaluatedPercent: percent(derivedCoverage.passed + derivedCoverage.findings, report.ruleCoverage.items.length),
      lastSuccessfulWindowsUpdateAt: typeof updateFacts.lastSuccessfulUpdateAt === "string"
        ? updateFacts.lastSuccessfulUpdateAt
        : "",
      windowsUpdateServiceState: typeof updateService.state === "string" ? updateService.state : "",
      windowsUpdateServiceStartMode: typeof updateService.startMode === "string" ? updateService.startMode : "",
      pendingReboot: typeof updateFacts.pendingReboot === "boolean" ? updateFacts.pendingReboot : null,
      antivirusProductCount: targetProducts.filter(product => product.category === "antivirus").length
    })
    evidenceIndex.push({
      runId: report.runId,
      assetId,
      sourceName: item.source.name,
      sourceType: item.source.type,
      sourceSha256: item.source.sha256,
      sourceBytes: item.source.bytes,
      digestScope: item.source.digestScope,
      keyId: item.source.keyId,
      encrypted: item.integrity.encrypted,
      outerReceipt: item.integrity.outerReceipt,
      innerManifest: item.integrity.innerManifest,
      auditChain: item.integrity.auditChain
    })
  }

  const productVersions = new Set(assets.map(item => item.productVersion))
  if (productVersions.size > 1) {
    addQualityIssue(dataQuality, "PRODUCT_VERSION_VARIANCE", "medium", "CASE",
      `同一案件混用 HostCheck ${[...productVersions].sort().join(", ")}。`, "確認差異是否影響 collector/schema，並在報告揭露版本。")
  }
  const rulePackVariants = new Map()
  for (const item of coverage) {
    if (!rulePackVariants.has(item.rulePackId)) rulePackVariants.set(item.rulePackId, new Set())
    rulePackVariants.get(item.rulePackId).add(`${item.rulePackVersion}|${item.rulePackSha256}`)
  }
  for (const [packId, variants] of rulePackVariants) {
    if (variants.size > 1) {
      addQualityIssue(dataQuality, "RULE_PACK_VARIANCE", "medium", "CASE",
        `同一案件的 ${packId} 出現多個版本或 digest。`, "統一規則包後重跑，或在報告中分組比較且說明不可直接橫比。")
    }
  }

  findings.sort(compareFindings)
  coverage.sort((left, right) => left.assetId.localeCompare(right.assetId) || left.ruleId.localeCompare(right.ruleId))
  productInventory.sort((left, right) =>
    left.assetId.localeCompare(right.assetId) ||
    left.category.localeCompare(right.category) ||
    left.productName.localeCompare(right.productName) ||
    left.version.localeCompare(right.version)
  )
  legacyAdapters.sort((left, right) =>
    left.assetId.localeCompare(right.assetId) || left.adapterId.localeCompare(right.adapterId)
  )
  assets.sort((left, right) => left.assetId.localeCompare(right.assetId) || left.runId.localeCompare(right.runId))
  const remediations = buildRemediations(findings)
  const severityCounts = Object.fromEntries(Object.keys(severityOrder).map(severity => [
    severity,
    findings.filter(item => item.severity === severity).length
  ]))
  const coverageCounts = {
    passed: coverage.filter(item => item.disposition === "passed").length,
    findings: coverage.filter(item => item.disposition === "finding").length,
    notEvaluated: coverage.filter(item => item.disposition === "not-evaluated").length
  }
  const targetProductsByCategory = Object.fromEntries([
    "adobe-flash-player",
    "adobe-acrobat",
    "java",
    "microsoft-office",
    "antivirus"
  ].map(category => [category, productInventory.filter(item => item.category === category).length]))
  const evidenceStatus = dataQuality.some(item => item.severity === "high")
    ? "incomplete-or-unverified"
    : dataQuality.length > 0 ? "review-required" : "verified-for-analyst-review"
  const reviewStatus = findings.length > 0 ? "findings-require-remediation-review" : "no-automated-findings-human-review-required"

  return {
    schemaVersion: 1,
    format: "hostcheck-case-analysis/v1",
    generatedAt: clock().toISOString(),
    engagementId: [...engagementIds][0],
    evidenceStatus,
    reviewStatus,
    summary: {
      runCount: loadedInputs.length,
      assetCount: new Set(assets.map(item => item.assetId)).size,
      completedRuns: assets.filter(item => item.status === "completed").length,
      partialRuns: assets.filter(item => item.status === "partial").length,
      collectorsCompleted: assets.reduce((sum, item) => sum + item.collectorsCompleted, 0),
      collectorsFailed: assets.reduce((sum, item) => sum + item.collectorsFailed, 0),
      findingCount: findings.length,
      uniqueFindingRules: new Set(findings.map(item => `${item.rulePackId}|${item.rulePackVersion}|${item.ruleId}`)).size,
      targetProductCount: productInventory.length,
      legacyAdapterCount: legacyAdapters.length,
      targetProductsByCategory,
      findingsBySeverity: severityCounts,
      coverage: {
        ...coverageCounts,
        total: coverage.length,
        evaluatedPercent: percent(coverageCounts.passed + coverageCounts.findings, coverage.length)
      },
      dataQualityIssueCount: dataQuality.length
    },
    assets,
    findings,
    remediations,
    coverage,
    productInventory,
    legacyAdapters,
    dataQuality,
    evidenceIndex,
    limitations: [...limitations].sort()
  }
}

export function renderExecutiveSummaryMarkdown(analysis) {
  const severity = analysis.summary.findingsBySeverity
  const topRemediations = analysis.remediations.slice(0, 20)
  const qualityRows = analysis.dataQuality.map(item =>
    `| ${markdownCell(item.severity)} | ${markdownCell(item.runId)} | ${markdownCell(item.message)} | ${markdownCell(item.recommendation)} |`
  ).join("\n")
  const remediationRows = topRemediations.map(item =>
    `| ${item.priority} | ${markdownCell(item.ruleId)} | ${markdownCell(item.title)} | ${item.impactedAssetCount} | ${markdownCell(item.recommendation)} |`
  ).join("\n")

  return `# ${markdownCell(analysis.engagementId)} 主機資安健診分析草稿

產生時間：${analysis.generatedAt}

> 本文件是結構化證據的自動彙整草稿，不是合格證明。分析師必須覆核 scope、完整性、未評估項目、誤報、資產重要性與改善證據。

## 執行摘要

- 執行批次：${analysis.summary.runCount}
- 資產數：${analysis.summary.assetCount}
- 完成／部分完成：${analysis.summary.completedRuns}／${analysis.summary.partialRuns}
- 自動發現：${analysis.summary.findingCount}（高 ${severity.high}、中 ${severity.medium}、低 ${severity.low}、資訊 ${severity.informational}）
- 指定產品版本紀錄：${analysis.summary.targetProductCount}
- 規則覆蓋率：${analysis.summary.coverage.evaluatedPercent}%
- 未評估規則：${analysis.summary.coverage.notEvaluated}
- Legacy Adapter 記錄：${analysis.summary.legacyAdapterCount}
- 證據狀態：${analysis.evidenceStatus}
- 覆核狀態：${analysis.reviewStatus}

## 優先改善項目

| 優先級 | 規則 | 問題 | 受影響資產 | 建議 |
|---|---|---|---:|---|
${remediationRows || "| - | - | 沒有自動規則型發現；仍需人工覆核 | 0 | 檢查 coverage 與限制事項 |"}

## 資料品質與證據缺口

| 等級 | Run ID | 問題 | 處理方式 |
|---|---|---|---|
${qualityRows || "| - | - | 沒有自動辨識的資料品質問題 | 仍須完成 QA 覆核 |"}

## 報告撰寫建議

1. 先描述書面 scope、抽樣方式、工具版本、規則包版本與執行日期。
2. 把 data-quality.csv 的 high/medium 項目列為報告限制，不可省略。
3. 依 remediation-plan.csv 補上責任人、期限、例外核准與複測證據。
4. 使用 product-inventory.csv 核對 Adobe、Java、Office 與防毒版本，並另以核准生命週期資料判斷 EOL／弱點。
5. 使用 findings-register.csv 撰寫技術發現；不要只引用數量或自動嚴重度。
6. 將 coverage.csv 的 not-evaluated 項目交由人工或其他受治理模組補查。
`
}

export function renderCaseHtml(analysis) {
  const remediationRows = analysis.remediations.slice(0, 100).map(item => `
    <tr><td>${escapeHtml(item.priority)}</td><td>${escapeHtml(item.ruleId)}</td><td>${escapeHtml(item.title)}</td><td>${item.impactedAssetCount}</td><td>${escapeHtml(item.recommendation)}</td></tr>`).join("")
  const qualityRows = analysis.dataQuality.slice(0, 200).map(item => `
    <tr><td>${escapeHtml(item.severity)}</td><td>${escapeHtml(item.runId)}</td><td>${escapeHtml(item.message)}</td><td>${escapeHtml(item.recommendation)}</td></tr>`).join("")
  const productRows = analysis.productInventory.slice(0, 500).map(item => `
    <tr><td>${escapeHtml(item.assetId)}</td><td>${escapeHtml(item.category)}</td><td>${escapeHtml(item.productName)}</td><td>${escapeHtml(item.version || "未取得")}</td><td>${escapeHtml(item.architecture)}</td><td>${escapeHtml(item.source)}</td></tr>`).join("")
  const severity = analysis.summary.findingsBySeverity
  return `<!doctype html>
<html lang="zh-Hant-TW"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>HostCheck 案件分析</title><style>
body{font-family:"Segoe UI","Noto Sans TC",sans-serif;background:#f5f7fa;color:#17202a;margin:0;padding:2rem}main{max-width:1200px;margin:auto;background:#fff;padding:2rem;border-radius:12px;box-shadow:0 2px 14px #0001}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.75rem}.card{background:#eef4f8;padding:1rem;border-radius:8px}table{width:100%;border-collapse:collapse;margin:1rem 0 2rem}th,td{border:1px solid #d8dee5;padding:.6rem;text-align:left;vertical-align:top}th{background:#eaf0f5}.notice{border-left:4px solid #a15c00;background:#fff7e8;padding:1rem}.high{color:#a61b1b;font-weight:700}
</style></head><body><main><h1>${escapeHtml(analysis.engagementId)} 主機資安健診分析</h1>
<p class="notice">自動彙整不等於符合；未評估、部分失敗及完整性缺口必須由分析師處理。</p>
<div class="grid"><div class="card">資產<br><strong>${analysis.summary.assetCount}</strong></div><div class="card">發現<br><strong>${analysis.summary.findingCount}</strong></div><div class="card">高風險<br><strong class="high">${severity.high}</strong></div><div class="card">指定產品<br><strong>${analysis.summary.targetProductCount}</strong></div><div class="card">Legacy Adapter<br><strong>${analysis.summary.legacyAdapterCount}</strong></div><div class="card">規則覆蓋率<br><strong>${analysis.summary.coverage.evaluatedPercent}%</strong></div><div class="card">未評估<br><strong>${analysis.summary.coverage.notEvaluated}</strong></div><div class="card">證據狀態<br><strong>${escapeHtml(analysis.evidenceStatus)}</strong></div></div>
<h2>優先改善項目</h2><table><thead><tr><th>優先級</th><th>規則</th><th>問題</th><th>資產數</th><th>建議</th></tr></thead><tbody>${remediationRows || "<tr><td colspan=\"5\">沒有自動規則型發現；仍須人工覆核。</td></tr>"}</tbody></table>
<h2>指定產品版本</h2><table><thead><tr><th>資產</th><th>類別</th><th>產品</th><th>版本</th><th>架構</th><th>來源</th></tr></thead><tbody>${productRows || "<tr><td colspan=\"6\">沒有取得指定產品版本。</td></tr>"}</tbody></table>
<h2>資料品質</h2><table><thead><tr><th>等級</th><th>Run</th><th>問題</th><th>處理</th></tr></thead><tbody>${qualityRows || "<tr><td colspan=\"4\">沒有自動辨識的資料品質問題。</td></tr>"}</tbody></table>
</main></body></html>`
}

function buildOutputFiles(analysis) {
  return {
    "analysis.json": `${JSON.stringify(analysis, null, 2)}\n`,
    "executive-summary.md": renderExecutiveSummaryMarkdown(analysis),
    "case-report.html": renderCaseHtml(analysis),
    "assets.csv": renderCsv([
      "runId", "generatedAt", "assetId", "hostId", "status", "profile", "productVersion",
      "collectorsCompleted", "collectorsFailed", "findingsHigh", "findingsMedium", "findingsLow",
      "findingsInformational", "coveragePassed", "coverageFindings", "coverageNotEvaluated", "coverageEvaluatedPercent",
      "lastSuccessfulWindowsUpdateAt", "windowsUpdateServiceState", "windowsUpdateServiceStartMode",
      "pendingReboot", "antivirusProductCount"
    ], analysis.assets),
    "product-inventory.csv": renderCsv([
      "runId", "assetId", "hostId", "category", "productName", "version", "publisher", "architecture",
      "installDate", "source", "state", "updateChannel", "definitionVersion", "definitionUpdatedAt"
    ], analysis.productInventory),
    "legacy-adapters.csv": renderCsv([
      "runId", "assetId", "hostId", "adapterId", "status", "binaryVersion", "approvedSha256",
      "parserVersion", "errorCategory", "stdoutBytes", "stderrBytes", "stdoutSha256", "stderrSha256",
      "lineCount", "nonEmptyLineCount", "recordCount", "processCount", "handleCount", "moduleCount"
    ], analysis.legacyAdapters),
    "findings-register.csv": renderCsv([
      "runId", "assetId", "hostId", "ruleId", "rulePackId", "rulePackVersion", "rulePackSha256",
      "severity", "category", "title", "description", "recommendation", "evidence"
    ], analysis.findings),
    "remediation-plan.csv": renderCsv([
      "priority", "ruleId", "rulePackId", "rulePackVersion", "rulePackSha256", "severity", "category",
      "title", "recommendation", "impactedAssetCount", "impactedAssets", "occurrenceCount", "runIds",
      "owner", "targetDate", "status", "verificationCriteria"
    ], analysis.remediations),
    "coverage.csv": renderCsv([
      "runId", "assetId", "ruleId", "rulePackId", "rulePackVersion", "rulePackSha256", "disposition"
    ], analysis.coverage),
    "data-quality.csv": renderCsv(["severity", "code", "runId", "message", "recommendation"], analysis.dataQuality),
    "evidence-index.json": `${JSON.stringify({
      schemaVersion: 1,
      engagementId: analysis.engagementId,
      generatedAt: analysis.generatedAt,
      sources: analysis.evidenceIndex
    }, null, 2)}\n`
  }
}

async function writeNewFile(filePath, content) {
  await writeFile(filePath, content, { encoding: "utf8", flag: "wx", mode: 0o600 })
}

export async function writeCaseAnalysis(outputDirectory, analysis) {
  const resolved = path.resolve(outputDirectory)
  if (resolved.startsWith("\\\\")) throw new Error("Analysis output must use a local path in offline mode")
  const files = buildOutputFiles(analysis)
  const outputBytes = Object.values(files).map(content => Buffer.byteLength(content, "utf8"))
  if (outputBytes.some(bytes => bytes > 128 * 1024 * 1024) || outputBytes.reduce((sum, bytes) => sum + bytes, 0) > 512 * 1024 * 1024) {
    throw new Error("Analysis output exceeds the bounded size limit")
  }
  await mkdir(path.dirname(resolved), { recursive: true, mode: 0o700 })
  const parent = await lstat(path.dirname(resolved))
  if (parent.isSymbolicLink()) throw new Error("Analysis output parent cannot be a symbolic link or junction")
  await mkdir(resolved, { recursive: false, mode: 0o700 })
  const item = await lstat(resolved)
  if (item.isSymbolicLink()) throw new Error("Analysis output cannot be a symbolic link or junction")

  for (const [name, content] of Object.entries(files)) await writeNewFile(path.join(resolved, name), content)
  const manifest = {
    schemaVersion: 1,
    format: "hostcheck-analysis-manifest/v1",
    engagementId: analysis.engagementId,
    generatedAt: analysis.generatedAt,
    files: Object.entries(files).map(([name, content]) => ({
      name,
      bytes: Buffer.byteLength(content, "utf8"),
      sha256: sha256(Buffer.from(content, "utf8"))
    }))
  }
  const manifestContent = `${JSON.stringify(manifest, null, 2)}\n`
  await writeNewFile(path.join(resolved, "analysis-manifest.json"), manifestContent)
  return {
    outputDirectory: resolved,
    fileCount: Object.keys(files).length + 1,
    manifest,
    manifestSha256: sha256(Buffer.from(manifestContent, "utf8"))
  }
}

export async function verifyCaseAnalysisDirectory(outputDirectory) {
  const resolved = path.resolve(outputDirectory)
  if (resolved.startsWith("\\\\")) throw new Error("Analysis output must use a local path in offline mode")
  const directory = await lstat(resolved)
  if (!directory.isDirectory() || directory.isSymbolicLink()) throw new Error("Analysis output must be a regular local directory")
  const manifestPath = path.join(resolved, "analysis-manifest.json")
  const manifestItem = await lstat(manifestPath)
  if (!manifestItem.isFile() || manifestItem.isSymbolicLink() || manifestItem.size > 1024 * 1024) {
    throw new Error("Analysis manifest is invalid")
  }
  let manifest
  try {
    manifest = JSON.parse(await readFile(manifestPath, "utf8"))
  } catch {
    throw new Error("Analysis manifest is not valid JSON")
  }
  if (manifest?.format !== "hostcheck-analysis-manifest/v1" || !Array.isArray(manifest.files)) {
    throw new Error("Unsupported analysis manifest")
  }
  if (manifest.files.length < 1 || manifest.files.length > 100) throw new Error("Analysis manifest file count is invalid")

  const names = new Set()
  const mismatches = []
  for (const artifact of manifest.files) {
    if (
      !artifact ||
      typeof artifact.name !== "string" ||
      !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/u.test(artifact.name) ||
      /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(artifact.name) ||
      path.basename(artifact.name) !== artifact.name ||
      names.has(artifact.name) ||
      !Number.isInteger(artifact.bytes) ||
      artifact.bytes < 0 ||
      artifact.bytes > 128 * 1024 * 1024 ||
      !/^[a-f0-9]{64}$/u.test(artifact.sha256)
    ) {
      throw new Error("Analysis manifest contains an invalid file entry")
    }
    names.add(artifact.name)
    const artifactPath = path.join(resolved, artifact.name)
    try {
      const item = await lstat(artifactPath)
      const details = await stat(artifactPath)
      if (!item.isFile() || item.isSymbolicLink() || details.size !== artifact.bytes) {
        mismatches.push(artifact.name)
        continue
      }
      const content = await readFile(artifactPath)
      if (sha256(content) !== artifact.sha256) mismatches.push(artifact.name)
    } catch (error) {
      if (error?.code === "ENOENT") mismatches.push(artifact.name)
      else throw error
    }
  }
  if (!names.has("analysis.json")) throw new Error("Analysis manifest is missing analysis.json")
  const expectedNames = new Set([...names, "analysis-manifest.json"])
  const directoryEntries = await readdir(resolved, { withFileTypes: true })
  if (directoryEntries.length > 101) throw new Error("Analysis output contains too many directory entries")
  for (const entry of directoryEntries) {
    if (!expectedNames.has(entry.name) || !entry.isFile()) mismatches.push(entry.name)
  }
  const uniqueMismatches = [...new Set(mismatches)].sort()
  return { valid: uniqueMismatches.length === 0, checked: names.size, mismatches: uniqueMismatches, manifest }
}
