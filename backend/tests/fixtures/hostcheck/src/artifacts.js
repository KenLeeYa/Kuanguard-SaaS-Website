import {
  constants,
  createCipheriv,
  createDecipheriv,
  createPrivateKey,
  createPublicKey,
  generateKeyPairSync,
  privateDecrypt,
  publicEncrypt,
  randomBytes,
  createHash
} from "node:crypto"
import { createReadStream } from "node:fs"
import { lstat, mkdir, readFile, stat, writeFile } from "node:fs/promises"
import path from "node:path"

export const maximumArtifactBytes = 128 * 1024 * 1024

export function stableStringify(value) {
  const normalize = item => {
    if (Array.isArray(item)) return item.map(normalize)
    if (!item || typeof item !== "object") return item
    return Object.fromEntries(
      Object.keys(item)
        .filter(key => item[key] !== undefined)
        .sort()
        .map(key => [key, normalize(item[key])])
    )
  }
  return JSON.stringify(normalize(value))
}

export function sha256(value) {
  return createHash("sha256").update(value).digest("hex")
}

export class AuditLog {
  #entries = []
  #clock

  constructor(clock = () => new Date()) {
    this.#clock = clock
  }

  append(event, data = {}) {
    const base = {
      sequence: this.#entries.length + 1,
      timestamp: this.#clock().toISOString(),
      event,
      data,
      previousHash: this.#entries.at(-1)?.entryHash ?? null
    }
    const entry = { ...base, entryHash: sha256(stableStringify(base)) }
    this.#entries.push(entry)
    return entry
  }

  entries() {
    return structuredClone(this.#entries)
  }

  toJsonLines() {
    return `${this.#entries.map(entry => stableStringify(entry)).join("\n")}\n`
  }

  verify() {
    let previousHash = null
    for (let index = 0; index < this.#entries.length; index += 1) {
      const { entryHash, ...base } = this.#entries[index]
      if (base.sequence !== index + 1 || base.previousHash !== previousHash) return false
      if (sha256(stableStringify(base)) !== entryHash) return false
      previousHash = entryHash
    }
    return true
  }
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;")
}

export function renderHtmlReport(report) {
  const findingRows = report.findings.map(finding => `
    <tr>
      <td><span class="severity ${escapeHtml(finding.severity)}">${escapeHtml(finding.severity)}</span></td>
      <td>${escapeHtml(finding.id)}</td>
      <td>${escapeHtml(finding.title)}</td>
      <td>${escapeHtml(finding.recommendation)}</td>
    </tr>`).join("")
  const collectorRows = report.collectors.map(item => `
    <tr><td>${escapeHtml(item.id)}</td><td>${escapeHtml(item.status)}</td><td>${escapeHtml(item.durationMs)}</td></tr>`).join("")

  return `<!doctype html>
<html lang="zh-Hant-TW">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>HostCheck 健診報告</title>
  <style>
    body{font-family:"Segoe UI","Noto Sans TC",sans-serif;margin:2rem;color:#17202a;background:#f7f9fb}
    main{max-width:1100px;margin:auto;background:#fff;padding:2rem;border-radius:12px;box-shadow:0 2px 14px #0001}
    table{width:100%;border-collapse:collapse;margin:1rem 0 2rem}th,td{border:1px solid #d8dee5;padding:.65rem;text-align:left;vertical-align:top}
    th{background:#eef3f8}.severity{font-weight:700;text-transform:uppercase}.high{color:#a61b1b}.medium{color:#a15c00}.low{color:#185c84}
    .meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.75rem}.card{background:#f2f6fa;padding:1rem;border-radius:8px}
    .notice{border-left:4px solid #2367a2;padding:.8rem 1rem;background:#eef6ff}
  </style>
</head>
<body><main>
  <h1>HostCheck 主機資安健診報告</h1>
  <div class="notice">本報告為自動化收集與規則比對結果，需由合格資安人員覆核；未評估不等於符合。</div>
  <section class="meta">
    <div class="card"><strong>Run ID</strong><br>${escapeHtml(report.runId)}</div>
    <div class="card"><strong>狀態</strong><br>${escapeHtml(report.status)}</div>
    <div class="card"><strong>案件</strong><br>${escapeHtml(report.engagement.engagementId)}</div>
    <div class="card"><strong>發現</strong><br>${escapeHtml(report.findings.length)}</div>
  </section>
  <h2>風險發現</h2>
  <table><thead><tr><th>等級</th><th>規則</th><th>問題</th><th>改善建議</th></tr></thead><tbody>${findingRows || "<tr><td colspan=\"4\">沒有產生規則型發現；仍須人工覆核未評估項目。</td></tr>"}</tbody></table>
  <h2>收集器狀態</h2>
  <table><thead><tr><th>收集器</th><th>狀態</th><th>毫秒</th></tr></thead><tbody>${collectorRows}</tbody></table>
  <p>Rule coverage：${escapeHtml(report.ruleCoverage.summary.passed)} passed、${escapeHtml(report.ruleCoverage.summary.findings)} findings、${escapeHtml(report.ruleCoverage.summary.notEvaluated)} not evaluated。</p>
</main></body></html>`
}

function csvCell(value) {
  return `"${String(value ?? "").replaceAll('"', '""')}"`
}

export function renderFindingsCsv(findings) {
  const header = ["id", "severity", "category", "title", "description", "recommendation"]
  const rows = findings.map(item => header.map(key => csvCell(item[key])).join(","))
  return `\uFEFF${header.map(csvCell).join(",")}\r\n${rows.join("\r\n")}\r\n`
}

function keyIdFromPublicKey(publicKey) {
  const publicObject = publicKey?.type === "public" ? publicKey : createPublicKey(publicKey)
  const der = publicObject.export({ type: "spki", format: "der" })
  return `sha256:${sha256(der)}`
}

export function encryptPayload(payload, publicKey) {
  const publicObject = createPublicKey(publicKey)
  const keyId = keyIdFromPublicKey(publicObject)
  const key = randomBytes(32)
  const iv = randomBytes(12)
  const aad = Buffer.from(`hostcheck-encrypted/v1|${keyId}`, "utf8")
  const plaintext = Buffer.from(stableStringify(payload), "utf8")
  let ciphertext
  let authenticationTag
  let wrappedKey
  try {
    const cipher = createCipheriv("aes-256-gcm", key, iv)
    cipher.setAAD(aad)
    ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()])
    authenticationTag = cipher.getAuthTag()
    wrappedKey = publicEncrypt(
      { key: publicObject, padding: constants.RSA_PKCS1_OAEP_PADDING, oaepHash: "sha256" },
      key
    )
  } finally {
    key.fill(0)
  }

  return {
    format: "hostcheck-encrypted/v1",
    algorithm: "RSA-OAEP-SHA256+A256GCM",
    keyId,
    iv: iv.toString("base64"),
    aad: aad.toString("base64"),
    wrappedKey: wrappedKey.toString("base64"),
    authenticationTag: authenticationTag.toString("base64"),
    ciphertext: ciphertext.toString("base64"),
    payloadSha256: sha256(plaintext)
  }
}

export function decryptPayload(container, privateKey, passphrase) {
  if (container?.format !== "hostcheck-encrypted/v1" || container.algorithm !== "RSA-OAEP-SHA256+A256GCM") {
    throw new Error("Unsupported encrypted artifact format")
  }
  if (!/^sha256:[a-f0-9]{64}$/u.test(container.keyId) || !/^[a-f0-9]{64}$/u.test(container.payloadSha256)) {
    throw new Error("Encrypted artifact has invalid key or payload identifiers")
  }
  const iv = Buffer.from(container.iv, "base64")
  const authenticationTag = Buffer.from(container.authenticationTag, "base64")
  const aad = Buffer.from(container.aad, "base64")
  const expectedAad = Buffer.from(`hostcheck-encrypted/v1|${container.keyId}`, "utf8")
  if (iv.length !== 12 || authenticationTag.length !== 16 || !aad.equals(expectedAad)) {
    throw new Error("Encrypted artifact parameters are invalid")
  }
  const privateObject = createPrivateKey({ key: privateKey, format: "pem", passphrase })
  const key = privateDecrypt(
    { key: privateObject, padding: constants.RSA_PKCS1_OAEP_PADDING, oaepHash: "sha256" },
    Buffer.from(container.wrappedKey, "base64")
  )
  let plaintext
  try {
    const decipher = createDecipheriv("aes-256-gcm", key, iv)
    decipher.setAAD(aad)
    decipher.setAuthTag(authenticationTag)
    plaintext = Buffer.concat([
      decipher.update(Buffer.from(container.ciphertext, "base64")),
      decipher.final()
    ])
  } finally {
    key.fill(0)
  }
  if (sha256(plaintext) !== container.payloadSha256) throw new Error("Decrypted payload digest mismatch")
  return JSON.parse(plaintext.toString("utf8"))
}

async function rejectSymbolicLink(targetPath, label) {
  const item = await lstat(targetPath)
  if (item.isSymbolicLink()) throw new Error(`${label} cannot be a symbolic link or junction`)
}

function rejectNetworkPath(targetPath, label) {
  if (targetPath.startsWith("\\\\")) throw new Error(`${label} must use a local path in offline mode`)
}

async function readBounded(filePath, label, maximumBytes, encoding) {
  const details = await stat(filePath)
  if (!details.isFile()) throw new Error(`${label} must be a regular file`)
  if (details.size > maximumBytes) throw new Error(`${label} exceeds ${maximumBytes} bytes`)
  return await readFile(filePath, encoding)
}

async function sha256File(filePath) {
  return await new Promise((resolve, reject) => {
    const hash = createHash("sha256")
    const stream = createReadStream(filePath)
    stream.on("error", reject)
    stream.on("data", chunk => hash.update(chunk))
    stream.on("end", () => resolve(hash.digest("hex")))
  })
}

function validateManifestEntry(artifact, names, label) {
  if (
    !artifact ||
    typeof artifact.name !== "string" ||
    !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/u.test(artifact.name) ||
    /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(artifact.name) ||
    path.basename(artifact.name) !== artifact.name ||
    names.has(artifact.name) ||
    !Number.isInteger(artifact.bytes) ||
    artifact.bytes < 0 ||
    artifact.bytes > maximumArtifactBytes ||
    !/^[a-f0-9]{64}$/u.test(artifact.sha256)
  ) {
    throw new Error(`${label} contains an invalid artifact entry`)
  }
  names.add(artifact.name)
}

export function verifyAuditJsonLines(content) {
  if (typeof content !== "string" || Buffer.byteLength(content, "utf8") > 16 * 1024 * 1024) {
    return { valid: false, checked: 0, lastHash: null, error: "Audit log is missing or exceeds the size limit" }
  }
  const lines = content.split(/\r?\n/u).filter(line => line.length > 0)
  if (lines.length < 1 || lines.length > 10000) {
    return { valid: false, checked: lines.length, lastHash: null, error: "Audit entry count is invalid" }
  }

  let previousHash = null
  for (let index = 0; index < lines.length; index += 1) {
    let entry
    try {
      entry = JSON.parse(lines[index])
    } catch {
      return { valid: false, checked: index, lastHash: previousHash, error: "Audit log contains invalid JSON" }
    }
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
      return { valid: false, checked: index, lastHash: previousHash, error: "Audit entry is invalid" }
    }
    const { entryHash, ...base } = entry
    if (
      base.sequence !== index + 1 ||
      base.previousHash !== previousHash ||
      !/^[a-f0-9]{64}$/u.test(entryHash) ||
      sha256(stableStringify(base)) !== entryHash
    ) {
      return { valid: false, checked: index, lastHash: previousHash, error: "Audit hash chain verification failed" }
    }
    previousHash = entryHash
  }
  return { valid: true, checked: lines.length, lastHash: previousHash, error: null }
}

export function verifyPayload(payload) {
  if (
    payload?.format !== "hostcheck-payload/v1" ||
    !payload.files ||
    typeof payload.files !== "object" ||
    Array.isArray(payload.files) ||
    payload.manifest?.format !== "hostcheck-manifest/v1" ||
    !Array.isArray(payload.manifest.files)
  ) {
    throw new Error("Invalid decrypted HostCheck payload")
  }
  if (payload.manifest.files.length < 1 || payload.manifest.files.length > 100) {
    throw new Error("Payload manifest file count is invalid")
  }
  if (
    !/^[a-z0-9][a-z0-9-]{8,80}$/u.test(payload.manifest.runId) ||
    typeof payload.manifest.generatedAt !== "string" ||
    Number.isNaN(new Date(payload.manifest.generatedAt).getTime())
  ) {
    throw new Error("Payload manifest identity is invalid")
  }

  const names = new Set()
  for (const artifact of payload.manifest.files) {
    validateManifestEntry(artifact, names, "Payload manifest")
    if (typeof payload.files[artifact.name] !== "string") throw new Error("Payload is missing a manifest file")
    const content = Buffer.from(payload.files[artifact.name], "utf8")
    if (content.length !== artifact.bytes || sha256(content) !== artifact.sha256) {
      throw new Error(`Payload digest mismatch: ${artifact.name}`)
    }
  }
  const extraFiles = Object.keys(payload.files).filter(name => !names.has(name))
  if (extraFiles.length > 0) throw new Error("Payload contains files that are not declared in the manifest")
  for (const requiredName of ["report.json", "audit.jsonl", "rule-coverage.json"]) {
    if (!names.has(requiredName)) throw new Error(`Payload is missing required file: ${requiredName}`)
  }
  const audit = verifyAuditJsonLines(payload.files["audit.jsonl"])
  if (!audit.valid) throw new Error(audit.error)
  return { valid: true, fileCount: names.size, runId: payload.manifest.runId, audit }
}

export async function readEncryptedArtifact(options) {
  const inputPath = path.resolve(options.inputPath)
  const privateKeyPath = path.resolve(options.privateKeyPath)
  rejectNetworkPath(inputPath, "Encrypted artifact")
  rejectNetworkPath(privateKeyPath, "Private key")
  await rejectSymbolicLink(inputPath, "Encrypted artifact")
  await rejectSymbolicLink(privateKeyPath, "Private key")
  if (typeof options.passphrase !== "string" || options.passphrase.length < 16) {
    throw new Error("HOSTCHECK_KEY_PASSPHRASE must contain at least 16 characters")
  }

  const artifactBytes = await readBounded(inputPath, "Encrypted artifact", maximumArtifactBytes)
  let container
  try {
    container = JSON.parse(artifactBytes.toString("utf8"))
  } catch {
    throw new Error("Encrypted artifact is not valid JSON")
  }
  const privateKey = await readBounded(privateKeyPath, "Private key", 65536, "utf8")
  const payload = decryptPayload(container, privateKey, options.passphrase)
  const payloadVerification = verifyPayload(payload)
  return {
    inputPath,
    inputBytes: artifactBytes.length,
    inputSha256: sha256(artifactBytes),
    keyId: container.keyId,
    payload,
    payloadVerification
  }
}

async function writeNewFile(filePath, content, mode = 0o600) {
  await writeFile(filePath, content, { encoding: typeof content === "string" ? "utf8" : undefined, flag: "wx", mode })
}

export async function generateRecipientKeyPair(outputDirectory, passphrase) {
  if (typeof passphrase !== "string" || passphrase.length < 16) {
    throw new Error("HOSTCHECK_KEY_PASSPHRASE must contain at least 16 characters")
  }
  const resolved = path.resolve(outputDirectory)
  rejectNetworkPath(resolved, "Key output directory")
  await mkdir(resolved, { recursive: true, mode: 0o700 })
  await rejectSymbolicLink(resolved, "Key output directory")
  const { publicKey, privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 3072,
    publicKeyEncoding: { type: "spki", format: "pem" },
    privateKeyEncoding: { type: "pkcs8", format: "pem", cipher: "aes-256-cbc", passphrase }
  })
  const keyId = keyIdFromPublicKey(publicKey)
  await writeNewFile(path.join(resolved, "hostcheck-public.pem"), publicKey, 0o644)
  await writeNewFile(path.join(resolved, "hostcheck-private.pem"), privateKey, 0o600)
  await writeNewFile(path.join(resolved, "key-info.json"), `${JSON.stringify({ schemaVersion: 1, keyId }, null, 2)}\n`, 0o600)
  return { outputDirectory: resolved, keyId }
}

function buildPayload(report, auditLog) {
  const files = {
    "report.json": `${JSON.stringify(report, null, 2)}\n`,
    "report.html": renderHtmlReport(report),
    "findings.csv": renderFindingsCsv(report.findings),
    "audit.jsonl": auditLog.toJsonLines(),
    "rule-coverage.json": `${JSON.stringify(report.ruleCoverage, null, 2)}\n`
  }
  const manifest = {
    schemaVersion: 1,
    format: "hostcheck-manifest/v1",
    runId: report.runId,
    generatedAt: report.generatedAt,
    files: Object.entries(files).map(([name, content]) => ({
      name,
      bytes: Buffer.byteLength(content, "utf8"),
      sha256: sha256(Buffer.from(content, "utf8"))
    }))
  }
  return { format: "hostcheck-payload/v1", manifest, files }
}

export async function writeRunArtifacts(options) {
  const {
    outputRoot,
    report,
    auditLog,
    encryptionRequired,
    allowPlaintextForDevelopment,
    recipientPublicKeyPath
  } = options
  if (!auditLog.verify()) throw new Error("Audit log chain verification failed before persistence")
  if (!/^[a-z0-9][a-z0-9-]{8,80}$/u.test(report.runId)) throw new Error("Invalid run id")

  const resolvedRoot = path.resolve(outputRoot)
  rejectNetworkPath(resolvedRoot, "Output root")
  await mkdir(resolvedRoot, { recursive: true, mode: 0o700 })
  await rejectSymbolicLink(resolvedRoot, "Output root")
  const runDirectory = path.join(resolvedRoot, report.runId)
  await mkdir(runDirectory, { recursive: false, mode: 0o700 })
  const payload = buildPayload(report, auditLog)

  if (encryptionRequired) {
    if (!recipientPublicKeyPath) throw new Error("A recipient public key is required for encrypted artifacts")
    const publicKeyPath = path.resolve(recipientPublicKeyPath)
    rejectNetworkPath(publicKeyPath, "Recipient public key")
    await rejectSymbolicLink(publicKeyPath, "Recipient public key")
    const publicKey = await readBounded(publicKeyPath, "Recipient public key", 65536, "utf8")
    const container = encryptPayload(payload, publicKey)
    const artifactName = "evidence.hcs.json"
    const artifactContent = `${JSON.stringify(container)}\n`
    await writeNewFile(path.join(runDirectory, artifactName), artifactContent)
    const receipt = {
      schemaVersion: 1,
      format: "hostcheck-receipt/v1",
      runId: report.runId,
      generatedAt: report.generatedAt,
      status: report.status,
      encryption: container.algorithm,
      keyId: container.keyId,
      artifacts: [{
        name: artifactName,
        bytes: Buffer.byteLength(artifactContent, "utf8"),
        sha256: sha256(Buffer.from(artifactContent, "utf8"))
      }]
    }
    await writeNewFile(path.join(runDirectory, "receipt.json"), `${JSON.stringify(receipt, null, 2)}\n`)
    return { runDirectory, encrypted: true, receipt }
  }

  if (!allowPlaintextForDevelopment) throw new Error("Plaintext output is not authorized")
  for (const [name, content] of Object.entries(payload.files)) await writeNewFile(path.join(runDirectory, name), content)
  await writeNewFile(path.join(runDirectory, "manifest.json"), `${JSON.stringify(payload.manifest, null, 2)}\n`)
  const receipt = {
    schemaVersion: 1,
    format: "hostcheck-receipt/v1",
    runId: report.runId,
    generatedAt: report.generatedAt,
    status: report.status,
    encryption: "none-development-only",
    artifacts: payload.manifest.files
  }
  await writeNewFile(path.join(runDirectory, "receipt.json"), `${JSON.stringify(receipt, null, 2)}\n`)
  return { runDirectory, encrypted: false, receipt }
}

export async function verifyRunDirectory(runDirectory) {
  const resolved = path.resolve(runDirectory)
  rejectNetworkPath(resolved, "Run directory")
  await rejectSymbolicLink(resolved, "Run directory")
  const receiptPath = path.join(resolved, "receipt.json")
  await rejectSymbolicLink(receiptPath, "Receipt")
  const receipt = JSON.parse(await readBounded(receiptPath, "Receipt", 1024 * 1024, "utf8"))
  if (receipt?.format !== "hostcheck-receipt/v1" || !Array.isArray(receipt.artifacts)) {
    throw new Error("Invalid HostCheck receipt")
  }
  if (receipt.artifacts.length < 1 || receipt.artifacts.length > 100) throw new Error("Invalid receipt artifact count")
  const mismatches = []
  const names = new Set()
  for (const artifact of receipt.artifacts) {
    if (
      typeof artifact.name !== "string" ||
      !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/u.test(artifact.name) ||
      /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/iu.test(artifact.name) ||
      path.basename(artifact.name) !== artifact.name ||
      names.has(artifact.name) ||
      !Number.isInteger(artifact.bytes) ||
      artifact.bytes < 0 ||
      artifact.bytes > maximumArtifactBytes ||
      !/^[a-f0-9]{64}$/u.test(artifact.sha256)
    ) {
      throw new Error("Receipt contains an invalid artifact entry")
    }
    names.add(artifact.name)
    const artifactPath = path.join(resolved, artifact.name)
    await rejectSymbolicLink(artifactPath, "Receipt artifact")
    const details = await stat(artifactPath)
    const digest = details.isFile() && details.size === artifact.bytes ? await sha256File(artifactPath) : null
    if (!details.isFile() || details.size !== artifact.bytes || digest !== artifact.sha256) mismatches.push(artifact.name)
  }
  return { valid: mismatches.length === 0, checked: receipt.artifacts.length, mismatches, receipt }
}

export async function verifyDecryptedRunDirectory(runDirectory) {
  const resolved = path.resolve(runDirectory)
  rejectNetworkPath(resolved, "Decrypted run directory")
  await rejectSymbolicLink(resolved, "Decrypted run directory")
  const manifestPath = path.join(resolved, "manifest.json")
  await rejectSymbolicLink(manifestPath, "Manifest")
  let manifest
  try {
    manifest = JSON.parse(await readBounded(manifestPath, "Manifest", 1024 * 1024, "utf8"))
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error("Manifest is not valid JSON")
    throw error
  }
  if (manifest?.format !== "hostcheck-manifest/v1" || !Array.isArray(manifest.files)) {
    throw new Error("Invalid HostCheck manifest")
  }
  if (manifest.files.length < 1 || manifest.files.length > 100) throw new Error("Invalid manifest file count")

  const names = new Set()
  const mismatches = []
  for (const artifact of manifest.files) {
    validateManifestEntry(artifact, names, "Manifest")
    const artifactPath = path.join(resolved, artifact.name)
    try {
      await rejectSymbolicLink(artifactPath, "Manifest artifact")
      const details = await stat(artifactPath)
      const digest = details.isFile() && details.size === artifact.bytes && details.size <= maximumArtifactBytes
        ? await sha256File(artifactPath)
        : null
      if (!details.isFile() || details.size !== artifact.bytes || digest !== artifact.sha256) mismatches.push(artifact.name)
    } catch (error) {
      if (error?.code === "ENOENT") mismatches.push(artifact.name)
      else throw error
    }
  }
  for (const requiredName of ["report.json", "audit.jsonl", "rule-coverage.json"]) {
    if (!names.has(requiredName)) throw new Error(`Manifest is missing required file: ${requiredName}`)
  }
  if (mismatches.length > 0) {
    return { valid: false, checked: names.size, mismatches, manifest, audit: null, report: null }
  }

  const auditContent = await readBounded(path.join(resolved, "audit.jsonl"), "Audit log", 16 * 1024 * 1024, "utf8")
  const audit = verifyAuditJsonLines(auditContent)
  if (!audit.valid) return { valid: false, checked: names.size, mismatches: ["audit.jsonl"], manifest, audit, report: null }

  let report
  try {
    report = JSON.parse(await readBounded(path.join(resolved, "report.json"), "Report", maximumArtifactBytes, "utf8"))
  } catch (error) {
    if (error instanceof SyntaxError) throw new Error("Report is not valid JSON")
    throw error
  }
  if (report.runId !== manifest.runId) throw new Error("Report run id does not match the manifest")
  return { valid: true, checked: names.size, mismatches: [], manifest, audit, report }
}

export async function decryptArtifact(options) {
  const encrypted = await readEncryptedArtifact(options)
  const payload = encrypted.payload

  const outputDirectory = path.resolve(options.outputDirectory)
  rejectNetworkPath(outputDirectory, "Decryption output directory")
  await mkdir(path.dirname(outputDirectory), { recursive: true, mode: 0o700 })
  await mkdir(outputDirectory, { recursive: false, mode: 0o700 })
  for (const [name, content] of Object.entries(payload.files)) await writeNewFile(path.join(outputDirectory, name), content)
  await writeNewFile(path.join(outputDirectory, "manifest.json"), `${JSON.stringify(payload.manifest, null, 2)}\n`)
  return {
    outputDirectory,
    fileCount: payload.manifest.files.length,
    runId: payload.manifest.runId,
    keyId: encrypted.keyId,
    inputSha256: encrypted.inputSha256
  }
}
