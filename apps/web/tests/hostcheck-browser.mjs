// Run with an authorized CUA tab already logged in and on a synthetic SHC batch.
// Uses the real file chooser and UI; no API interception or injected session.
import assert from "node:assert/strict";

export async function verifyHostCheckUpload(tab, paths, expectedFindingCount) {
  const chooserPromise = tab.playwright.waitForEvent("filechooser");
  await tab.playwright.locator('input[type="file"]').click();
  const chooser = await chooserPromise;
  await chooser.setFiles(paths);
  const selection = await tab.getAXState({ emit: false, disableDiffing: true });
  assert.match(selection, new RegExp(`已選擇\\s+${paths.length}\\s+個檔案`));
  await tab.playwright.getByRole("button", { name: "送出背景分析", exact: true }).click();
  await tab.playwright.getByText("證據已入庫；分析結果將由背景工作完成後顯示。", { exact: false }).waitFor({ state: "visible", timeoutMs: 30000 });
  await tab.playwright.getByTestId("hostcheck-result").waitFor({ state: "visible", timeoutMs: 30000 });
  const text = await tab.playwright.getByTestId("hostcheck-result").innerText();
  assert.match(text, /尚未人工核定、尚未發布/);
  assert.match(text, new RegExp(`風險發現\\s+${expectedFindingCount}\\s`));
  const state = await tab.getAXState({ emit: false, disableDiffing: true });
  assert.match(state, /背景工作： 已完成/);
  return { actual_file_chooser: true, file_count: paths.length, findings: expectedFindingCount, pending_human_review: true };
}

export async function verifyPlaintextRejected(tab, plaintextPath) {
  const chooserPromise = tab.playwright.waitForEvent("filechooser");
  await tab.playwright.locator('input[type="file"]').click();
  await (await chooserPromise).setFiles([plaintextPath]);
  await tab.playwright.getByRole("button", { name: "送出背景分析", exact: true }).click();
  await tab.playwright.getByText("只接受 evidence.hcs.json 與對應 receipt.json；不接受明文報告。", { exact: true }).waitFor({ state: "visible" });
  return { plaintext_rejected: true };
}
