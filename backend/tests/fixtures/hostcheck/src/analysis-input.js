import { lstat, readFile, stat } from "node:fs/promises"
import path from "node:path"
import {
  maximumArtifactBytes,
  readEncryptedArtifact,
  sha256,
  verifyDecryptedRunDirectory,
  verifyRunDirectory
} from "./artifacts.js"
import { containsSecretMarker } from "./privacy.js"

const severityValues = new Set(["high", "medium", "low", "informational"])
const dispositionValues = new Set(["finding", "passed", "not-evaluated"])

function assertObject(value, label) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error(`${label} must be an object`)
}

function assertString(value, label, maximumLength = 1000) {
  if (typeof value !== "string" || value.length < 1 || value.length > maximumLength || /[\u0000-\u001f]/u.test(value)) {
    throw new Error(`${label} must be a bounded string`)
  }
}

function assertNonNegativeInteger(value, label) {
  if (!Number.isInteger(value) || value < 0) throw new Error(`${label} must be a non-negative integer`)
}

export function validateSanitizedReport(report) {
  assertObject(report, "Report")
  if (report.schemaVersion !== 1) throw new Error("Unsupported report schemaVersion")
  assertObject(report.product, "Report product")
  if (report.product.name !== "HostCheck") throw new Error("Unsupported report product")
  assertString(report.product.version, "Report product version", 80)
  if (!/^[a-z0-9][a-z0-9-]{8,80}$/u.test(report.runId)) throw new Error("Report has an invalid run id")
  if (typeof report.generatedAt !== "string" || Number.isNaN(new Date(report.generatedAt).getTime())) {
    throw new Error("Report has an invalid generatedAt timestamp")
  }
  if (!["completed", "partial"].includes(report.status)) throw new Error("Report has an invalid status")

  assertObject(report.engagement, "Report engagement")
  assertString(report.engagement.engagementId, "Report engagement id", 120)
  assertString(report.engagement.assetId, "Report asset id", 120)
  assertString(report.profile, "Report profile", 80)
  assertObject(report.host, "Report host")
  assertObject(report.privacy, "Report privacy")
  for (const key of ["redactionApplied", "identityPseudonymized", "ipAddressesMasked", "pseudonymsStableAcrossRuns"]) {
    if (typeof report.privacy[key] !== "boolean") throw new Error(`Report privacy ${key} must be boolean`)
  }
  if (!report.privacy.redactionApplied || !report.privacy.identityPseudonymized || !report.privacy.ipAddressesMasked) {
    throw new Error("Analysis input does not assert all required privacy safeguards")
  }
  assertObject(report.facts, "Report facts")

  if (!Array.isArray(report.collectors) || report.collectors.length > 100) throw new Error("Report collectors are invalid")
  const collectorIds = new Set()
  for (const [index, collector] of report.collectors.entries()) {
    assertObject(collector, `Collector ${index}`)
    assertString(collector.id, `Collector ${index} id`, 120)
    if (collectorIds.has(collector.id)) throw new Error(`Report has duplicate collector id: ${collector.id}`)
    collectorIds.add(collector.id)
    if (!["completed", "failed"].includes(collector.status)) throw new Error(`Collector ${index} has an invalid status`)
    assertNonNegativeInteger(collector.durationMs, `Collector ${index} duration`)
    if (collector.error !== null && typeof collector.error !== "string") throw new Error(`Collector ${index} error is invalid`)
  }

  if (!Array.isArray(report.findings) || report.findings.length > 10000) throw new Error("Report findings are invalid")
  const findingIds = new Set()
  for (const [index, finding] of report.findings.entries()) {
    assertObject(finding, `Finding ${index}`)
    for (const key of ["id", "category", "title", "description", "recommendation"]) {
      assertString(finding[key], `Finding ${index} ${key}`, key === "recommendation" ? 8000 : 4000)
    }
    if (!severityValues.has(finding.severity)) throw new Error(`Finding ${index} severity is invalid`)
    assertObject(finding.rulePack, `Finding ${index} rule pack`)
    assertString(finding.rulePack.id, `Finding ${index} rule pack id`, 120)
    assertString(finding.rulePack.version, `Finding ${index} rule pack version`, 80)
    const findingKey = `${finding.rulePack.id}|${finding.rulePack.version}|${finding.id}`
    if (findingIds.has(findingKey)) throw new Error(`Report has a duplicate finding: ${finding.id}`)
    findingIds.add(findingKey)
    if (finding.rulePack.sha256 !== undefined && !/^[a-f0-9]{64}$/u.test(finding.rulePack.sha256)) {
      throw new Error(`Finding ${index} rule pack digest is invalid`)
    }
    if (finding.evidence !== undefined && (!Array.isArray(finding.evidence) || finding.evidence.length > 100)) {
      throw new Error(`Finding ${index} evidence is invalid`)
    }
  }

  assertObject(report.ruleCoverage, "Report rule coverage")
  assertObject(report.ruleCoverage.summary, "Report coverage summary")
  for (const key of ["passed", "findings", "notEvaluated"]) {
    assertNonNegativeInteger(report.ruleCoverage.summary[key], `Report coverage ${key}`)
  }
  if (!Array.isArray(report.ruleCoverage.items) || report.ruleCoverage.items.length > 10000) {
    throw new Error("Report coverage items are invalid")
  }
  const coverageIds = new Set()
  for (const [index, item] of report.ruleCoverage.items.entries()) {
    assertObject(item, `Coverage item ${index}`)
    assertString(item.ruleId, `Coverage item ${index} rule id`, 120)
    assertString(item.rulePackId, `Coverage item ${index} rule pack id`, 120)
    if (!dispositionValues.has(item.disposition)) throw new Error(`Coverage item ${index} disposition is invalid`)
    const coverageKey = `${item.rulePackId}|${item.rulePackVersion ?? ""}|${item.ruleId}`
    if (coverageIds.has(coverageKey)) throw new Error(`Report has duplicate coverage for ${item.ruleId}`)
    coverageIds.add(coverageKey)
  }
  if (!Array.isArray(report.limitations) || report.limitations.length > 100) throw new Error("Report limitations are invalid")
  report.limitations.forEach((item, index) => assertString(item, `Report limitation ${index}`, 4000))
  if (containsSecretMarker(report)) throw new Error("Analysis input contains a possible unredacted secret marker")
  return report
}

function rejectNetworkPath(targetPath, label) {
  if (targetPath.startsWith("\\\\")) throw new Error(`${label} must use a local path in offline mode`)
}

async function pathType(targetPath) {
  const item = await lstat(targetPath)
  if (item.isSymbolicLink()) throw new Error("Analysis input cannot be a symbolic link or junction")
  if (item.isDirectory()) return "directory"
  if (item.isFile()) return "file"
  throw new Error("Analysis input must be a regular file or directory")
}

async function exists(targetPath) {
  try {
    await stat(targetPath)
    return true
  } catch (error) {
    if (error?.code === "ENOENT") return false
    throw error
  }
}

async function readJsonFile(filePath, label) {
  const item = await lstat(filePath)
  if (item.isSymbolicLink()) throw new Error(`${label} cannot be a symbolic link or junction`)
  const details = await stat(filePath)
  if (!details.isFile() || details.size > maximumArtifactBytes) throw new Error(`${label} is not a bounded regular file`)
  const bytes = await readFile(filePath)
  try {
    return { value: JSON.parse(bytes.toString("utf8")), sha256: sha256(bytes), bytes: bytes.length }
  } catch {
    throw new Error(`${label} is not valid JSON`)
  }
}

function buildLoadedInput(report, source, integrity) {
  validateSanitizedReport(report)
  const reportBytes = Buffer.byteLength(JSON.stringify(report), "utf8")
  if (reportBytes > 32 * 1024 * 1024) throw new Error("Analysis report exceeds 32 MiB")
  return {
    report,
    source: {
      name: source.name,
      type: source.type,
      sha256: source.sha256,
      bytes: source.bytes,
      digestScope: source.digestScope,
      keyId: source.keyId ?? null
    },
    integrity
  }
}

async function loadEncrypted(inputPath, options, outerReceipt) {
  if (!options.privateKeyPath) throw new Error("--private-key is required for encrypted analysis input")
  const encrypted = await readEncryptedArtifact({
    inputPath,
    privateKeyPath: options.privateKeyPath,
    passphrase: options.passphrase
  })
  let report
  try {
    report = JSON.parse(encrypted.payload.files["report.json"])
  } catch {
    throw new Error("Encrypted payload report is not valid JSON")
  }
  if (report.runId !== encrypted.payload.manifest.runId) throw new Error("Encrypted report run id does not match its manifest")
  return buildLoadedInput(report, {
    name: path.basename(inputPath),
    type: outerReceipt === "verified" ? "encrypted-run-directory" : "encrypted-evidence-file",
    sha256: encrypted.inputSha256,
    bytes: encrypted.inputBytes,
    digestScope: "evidence.hcs.json",
    keyId: encrypted.keyId
  }, {
    encrypted: true,
    outerReceipt,
    innerManifest: "verified",
    auditChain: "verified"
  })
}

async function loadDirectory(inputPath, options) {
  const evidencePath = path.join(inputPath, "evidence.hcs.json")
  const reportPath = path.join(inputPath, "report.json")
  const receiptPath = path.join(inputPath, "receipt.json")
  const manifestPath = path.join(inputPath, "manifest.json")

  if (await exists(evidencePath)) {
    let outerReceipt = "not-present"
    if (await exists(receiptPath)) {
      const verification = await verifyRunDirectory(inputPath)
      if (!verification.valid) throw new Error(`Run receipt verification failed: ${verification.mismatches.join(", ")}`)
      outerReceipt = "verified"
    }
    return await loadEncrypted(evidencePath, options, outerReceipt)
  }

  if (!(await exists(reportPath))) throw new Error("Analysis directory has neither evidence.hcs.json nor report.json")
  let report
  let innerManifest = "not-present"
  let auditChain = "not-present"
  if (await exists(manifestPath)) {
    const verification = await verifyDecryptedRunDirectory(inputPath)
    if (!verification.valid) throw new Error(`Decrypted run verification failed: ${verification.mismatches.join(", ")}`)
    report = verification.report
    innerManifest = "verified"
    auditChain = "verified"
  } else {
    report = (await readJsonFile(reportPath, "Report")).value
  }

  let outerReceipt = "not-present"
  if (await exists(receiptPath)) {
    const verification = await verifyRunDirectory(inputPath)
    if (!verification.valid) throw new Error(`Run receipt verification failed: ${verification.mismatches.join(", ")}`)
    outerReceipt = "verified"
  }
  const sourceFile = await readJsonFile(reportPath, "Report")
  return buildLoadedInput(report, {
    name: path.basename(inputPath),
    type: innerManifest === "verified" ? "decrypted-run-directory" : "report-directory",
    sha256: sourceFile.sha256,
    bytes: sourceFile.bytes,
    digestScope: "report.json"
  }, {
    encrypted: false,
    outerReceipt,
    innerManifest,
    auditChain
  })
}

async function loadFile(inputPath, options) {
  const parsed = await readJsonFile(inputPath, "Analysis input")
  if (parsed.value?.format === "hostcheck-encrypted/v1") return await loadEncrypted(inputPath, options, "not-present")
  return buildLoadedInput(parsed.value, {
    name: path.basename(inputPath),
    type: "report-json",
    sha256: parsed.sha256,
    bytes: parsed.bytes,
    digestScope: "report.json"
  }, {
    encrypted: false,
    outerReceipt: "not-present",
    innerManifest: "not-present",
    auditChain: "not-present"
  })
}

export async function loadAnalysisInputs(inputPaths, options = {}) {
  if (!Array.isArray(inputPaths) || inputPaths.length < 1 || inputPaths.length > 200) {
    throw new Error("Analysis requires 1 to 200 input paths")
  }
  const resolvedPaths = inputPaths.map(item => path.resolve(item))
  if (new Set(resolvedPaths.map(item => item.toLowerCase())).size !== resolvedPaths.length) {
    throw new Error("Duplicate analysis input paths are not allowed")
  }

  const loaded = []
  for (const inputPath of resolvedPaths) {
    rejectNetworkPath(inputPath, "Analysis input")
    const type = await pathType(inputPath)
    loaded.push(type === "directory"
      ? await loadDirectory(inputPath, options)
      : await loadFile(inputPath, options))
  }
  const runIds = loaded.map(item => item.report.runId)
  if (new Set(runIds).size !== runIds.length) throw new Error("Duplicate report run ids are not allowed")
  const engagements = new Set(loaded.map(item => item.report.engagement.engagementId))
  if (engagements.size !== 1) throw new Error("Analysis inputs must belong to the same engagement")
  const assetKeys = loaded.map(item => {
    const report = item.report
    if (report.engagement.assetId !== "AUTO") return report.engagement.assetId
    return typeof report.host.computerName === "string" ? report.host.computerName : report.runId
  })
  if (new Set(assetKeys).size !== assetKeys.length) {
    throw new Error("Analysis accepts only one run per asset; analyze baseline and retest as separate snapshots")
  }
  const totalReportBytes = loaded.reduce((sum, item) => sum + Buffer.byteLength(JSON.stringify(item.report), "utf8"), 0)
  if (totalReportBytes > 256 * 1024 * 1024) throw new Error("Combined analysis reports exceed 256 MiB")
  return loaded
}
