import { createHmac, randomBytes } from "node:crypto"

const secretKeyPattern = /(password|passwd|token|secret|authorization|credential|privatekey|connectionstring)/iu
const safeSecurityMetadataKeys = new Set(["passwordRequired", "passwordLastSet", "passwordExpires"])
const identityPathPatterns = [
  /(^|\.)computerName$/u,
  /(^|\.)domain$/u,
  /(^|\.)accounts\.(users|administrators)\.\d+\.(name|sid)$/u,
  /(^|\.)services\.items\.\d+\.startAccount$/u
]

function pseudonymize(value, key) {
  return `id-${createHmac("sha256", key).update(String(value), "utf8").digest("hex").slice(0, 16)}`
}

function maskIpv4(value) {
  return value.replace(/\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b/gu, (match, a, b, c, d) => {
    const parts = [a, b, c, d].map(Number)
    return parts.every(part => part >= 0 && part <= 255) ? `${a}.${b}.${c}.x` : match
  })
}

function maskIpv6(value) {
  if (!value.includes(":")) return value
  return value.replace(/\b(?:[0-9a-f]{1,4}:){2,7}[0-9a-f]{0,4}\b/giu, match => {
    const visible = match.split(":").slice(0, 2).join(":")
    return `${visible}:…`
  })
}

export function redactSensitiveText(value) {
  return value
    .replace(/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/gu, "[REDACTED PRIVATE KEY]")
    .replace(/\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/giu, "$1 [REDACTED]")
    .replace(/\b(password|passwd|token|secret)\s*[:=]\s*[^\s,;]+/giu, "$1=[REDACTED]")
}

export function createPrivacyContext(config, environment = process.env) {
  const configured = environment[config.pseudonymizationKeyEnvironment]
  const key = configured ? Buffer.from(configured, "utf8") : randomBytes(32)
  return {
    config,
    key,
    stableAcrossRuns: Boolean(configured)
  }
}

export function sanitizeForPersistence(value, context, currentPath = "") {
  const { config, key } = context
  if (value === null || value === undefined || typeof value === "boolean" || typeof value === "number") return value

  if (typeof value === "string") {
    let result = config.redactSecrets ? redactSensitiveText(value) : value
    if (config.pseudonymizeIdentity && identityPathPatterns.some(pattern => pattern.test(currentPath))) {
      result = pseudonymize(result, key)
    }
    if (config.maskIpAddresses) result = maskIpv6(maskIpv4(result))
    return result.length > 16384 ? `${result.slice(0, 16384)}…[TRUNCATED]` : result
  }

  if (Array.isArray(value)) {
    return value.slice(0, config.maxArrayItems).map((item, index) =>
      sanitizeForPersistence(item, context, currentPath ? `${currentPath}.${index}` : String(index))
    )
  }

  if (typeof value === "object") {
    const output = {}
    for (const [keyName, child] of Object.entries(value)) {
      const childPath = currentPath ? `${currentPath}.${keyName}` : keyName
      if (
        config.redactSecrets &&
        secretKeyPattern.test(keyName) &&
        keyName !== "recipientPublicKeyPath" &&
        !safeSecurityMetadataKeys.has(keyName)
      ) {
        output[keyName] = "[REDACTED]"
      } else {
        output[keyName] = sanitizeForPersistence(child, context, childPath)
      }
    }
    return output
  }

  return String(value)
}

export function containsSecretMarker(value) {
  const serialized = JSON.stringify(value)
  return /-----BEGIN [A-Z ]*PRIVATE KEY-----|\bBearer\s+[A-Za-z0-9._~+/=-]{8,}|\bBasic\s+[A-Za-z0-9+/=]{8,}|\b(password|passwd|token|secret)\s*[:=]\s*(?!\[REDACTED\])/iu.test(serialized)
}
