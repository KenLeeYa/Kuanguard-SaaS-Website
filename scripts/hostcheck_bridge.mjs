// Local adapter: execute the source workspace's public Analyzer, never collectors.
import { readFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

try {
  let input = "";
  for await (const chunk of process.stdin) input += chunk;
  const request = JSON.parse(input);
  const moduleAt = name => import(pathToFileURL(path.join(request.workspace, "src", name)).href);
  const { loadAnalysisInputs } = await moduleAt("analysis-input.js");
  const { buildCaseAnalysis } = await moduleAt("analysis.js");
  const loaded = await loadAnalysisInputs(request.directories, {
    privateKeyPath: request.privateKeyPath,
    passphrase: process.env.HOSTCHECK_KEY_PASSPHRASE,
  });
  for (const item of loaded) {
    const receipt = JSON.parse(await readFile(path.join(request.directories[loaded.indexOf(item)], "receipt.json"), "utf8"));
    if (!item.integrity.encrypted || item.integrity.outerReceipt !== "verified" ||
        item.report.engagement.engagementId !== request.engagementId ||
        !request.assets.includes(item.report.engagement.assetId) ||
        item.source.keyId !== request.keyId || receipt.runId !== item.report.runId ||
        receipt.status !== item.report.status || receipt.generatedAt !== item.report.generatedAt) {
      throw new Error("Binding mismatch");
    }
  }
  const analysis = buildCaseAnalysis(loaded);
  process.stdout.write(JSON.stringify({ format: "kuanguard.hostcheck-analysis/1", analysis,
    runs: loaded.map(item => ({ runId: item.report.runId, assetId: item.report.engagement.assetId,
      observedAt: item.report.generatedAt, integrity: item.integrity, source: item.source })) }));
} catch {
  // Source errors may contain evidence or local paths. Never forward them.
  process.stderr.write("HOSTCHECK_ANALYSIS_REJECTED\n");
  process.exitCode = 1;
}
