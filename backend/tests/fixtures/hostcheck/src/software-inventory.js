const categoryOrder = Object.freeze({
  "adobe-flash-player": 0,
  "adobe-acrobat": 1,
  java: 2,
  "microsoft-office": 3,
  antivirus: 4
})

function text(value, maximumLength = 500) {
  if (value === null || value === undefined) return ""
  return String(value).replace(/[\u0000-\u001f]/gu, " ").trim().slice(0, maximumLength)
}

function classifyInstalledProduct(name) {
  if (/\b(?:adobe\s+)?flash(?:\s+player)?\b/iu.test(name)) return "adobe-flash-player"
  if (/\badobe\s+(?:acrobat|reader)\b|\bacrobat\s+reader\b/iu.test(name)) return "adobe-acrobat"
  if (/\b(?:java(?:\(tm\))?|java\s+se|jre|jdk|openjdk|temurin|corretto|semeru|zulu)\b/iu.test(name)) return "java"
  if (/\bmicrosoft\s+(?:365|office)\b|\boffice\s+(?:click-to-run|professional|standard|home)\b/iu.test(name)) {
    return "microsoft-office"
  }
  if (
    /\b(?:anti-?virus|endpoint\s+(?:security|protection)|trend\s+micro|symantec\s+endpoint|norton|mcafee|eset|kaspersky|sophos|bitdefender|crowdstrike|sentinelone)\b/iu.test(name)
  ) {
    return "antivirus"
  }
  return null
}

function toRow(category, item, defaultSource) {
  return {
    category,
    productName: text(item.displayName ?? item.name ?? item.provider, 500),
    version: text(item.displayVersion ?? item.version ?? item.productVersion, 200),
    publisher: text(item.publisher, 300),
    architecture: text(item.architecture, 80),
    installDate: text(item.installDate, 100),
    source: text(item.source ?? defaultSource, 120),
    state: text(item.state ?? item.productStateHex ?? item.productState, 120),
    updateChannel: text(item.updateChannel, 500),
    definitionVersion: text(item.definitionVersion ?? item.antivirusSignatureVersion, 200),
    definitionUpdatedAt: text(item.definitionUpdatedAt ?? item.antivirusSignatureLastUpdated, 100)
  }
}

function array(value) {
  if (Array.isArray(value)) return value
  return value && typeof value === "object" ? [value] : []
}

export function extractTargetProductInventory(facts) {
  if (!facts || typeof facts !== "object" || Array.isArray(facts)) return []
  const output = []
  const software = facts.software && typeof facts.software === "object" ? facts.software : {}
  for (const item of array(software.items)) {
    if (!item || typeof item !== "object") continue
    const name = text(item.displayName ?? item.name, 500)
    const category = classifyInstalledProduct(name)
    if (category && name) output.push(toRow(category, { ...item, displayName: name }, "uninstall-registry"))
  }
  for (const item of array(software.officeClickToRun)) {
    if (item && typeof item === "object") output.push(toRow("microsoft-office", item, "office-click-to-run"))
  }
  for (const item of array(software.javaRuntimes)) {
    if (item && typeof item === "object") output.push(toRow("java", item, "java-registry"))
  }

  const endpoint = facts.endpointProtection && typeof facts.endpointProtection === "object"
    ? facts.endpointProtection
    : {}
  if (endpoint.available === true) {
    output.push(toRow("antivirus", {
      displayName: endpoint.provider || "Microsoft Defender",
      displayVersion: endpoint.productVersion,
      publisher: "Microsoft Corporation",
      source: "defender-status",
      state: endpoint.antivirusEnabled === false ? "disabled" : endpoint.antivirusEnabled === true ? "enabled" : "",
      definitionVersion: endpoint.antivirusSignatureVersion,
      definitionUpdatedAt: endpoint.antivirusSignatureLastUpdated
    }, "defender-status"))
  }
  for (const item of array(endpoint.products)) {
    if (item && typeof item === "object") output.push(toRow("antivirus", item, "windows-security-center"))
  }

  const deduplicated = new Map()
  for (const item of output) {
    if (!item.productName) continue
    const key = [item.category, item.productName.toLowerCase(), item.version.toLowerCase(), item.architecture.toLowerCase()].join("|")
    if (!deduplicated.has(key)) deduplicated.set(key, item)
  }
  return [...deduplicated.values()].sort((left, right) =>
    categoryOrder[left.category] - categoryOrder[right.category] ||
    left.productName.localeCompare(right.productName) ||
    left.version.localeCompare(right.version)
  )
}
