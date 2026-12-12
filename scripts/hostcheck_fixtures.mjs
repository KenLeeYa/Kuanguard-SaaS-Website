// Creates encrypted synthetic runs using HostCheck's real artifact writer. No host collection.
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
const [workspace, output] = process.argv.slice(2);
if (!workspace || !output) throw new Error("Usage: hostcheck_fixtures.mjs WORKSPACE NEW_OUTPUT");
const { AuditLog, generateRecipientKeyPair, writeRunArtifacts } = await import(pathToFileURL(path.join(workspace, "src/artifacts.js")).href);
const keys = await generateRecipientKeyPair(path.join(output, "keys"), process.env.HOSTCHECK_KEY_PASSPHRASE);
const runs = [];
for (const [index, name] of ["demo-workstation", "demo-server"].entries()) {
  const report = JSON.parse(await readFile(new URL(`../samples/hostcheck/${name}.json`, import.meta.url), "utf8"));
  report.engagement = { engagementId: "KUANGUARD-SYNTHETIC-LOCAL", assetId: `192.0.2.${index ? 20 : 10}` };
  const auditLog = new AuditLog();
  auditLog.append("synthetic.fixture", { synthetic: true });
  const result = await writeRunArtifacts({ outputRoot: path.join(output, "runs"), report, auditLog,
    encryptionRequired: true, allowPlaintextForDevelopment: false, recipientPublicKeyPath: path.join(output, "keys/hostcheck-public.pem") });
  runs.push(result.runDirectory);
}
await writeFile(path.join(output, "fixtures.json"), JSON.stringify({ keyId: keys.keyId, runs }, null, 2), { flag: "wx" });
process.stdout.write(JSON.stringify({ synthetic: true, runCount: runs.length }));
