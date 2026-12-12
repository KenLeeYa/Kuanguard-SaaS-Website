// Use an authorized CUA tab on the isolated synthetic SHC batch. No mocked API or injected session.
import assert from "node:assert/strict";

export async function uploadEndpointExchange(tab, paths, expected) {
  const pending = tab.playwright.waitForEvent("filechooser");
  await tab.playwright.locator('input[type="file"]').click();
  await (await pending).setFiles(paths);
  assert.match(await tab.getAXState({ emit: false, disableDiffing: true }), /已選擇\s+2\s+個檔案/);
  await tab.playwright.getByRole("button", { name: "送出背景分析", exact: true }).click();
  await tab.playwright.getByText("證據已入庫；分析結果將由背景工作完成後顯示。", { exact: false }).waitFor({ state: "visible", timeoutMs: 30000 });
  await tab.playwright.getByTestId("endpoint-health-result").waitFor({ state: "visible", timeoutMs: 30000 });
  const text = await tab.playwright.getByTestId("endpoint-health-result").innerText();
  assert.match(text, /尚未人工核定、尚未發布/);
  for (const [label, count] of Object.entries(expected)) assert.match(text, new RegExp(`${label}\\s+${count}\\s`));
  return { actual_file_chooser: true, expected, pending_review: true };
}

export async function rejectCorruptExchange(tab, paths) {
  const pending = tab.playwright.waitForEvent("filechooser");
  await tab.playwright.locator('input[type="file"]').click();
  await (await pending).setFiles(paths);
  await tab.playwright.getByRole("button", { name: "送出背景分析", exact: true }).click();
  await tab.playwright.getByText("交換檔與清單雜湊不符，請清除後重新選擇。", { exact: true }).waitFor({ state: "visible" });
  await tab.playwright.getByRole("button", { name: "清除檔案", exact: true }).click();
  assert.match(await tab.getAXState({ emit: false, disableDiffing: true }), /已選擇\s+0\s+個檔案/);
  return { corrupt_exchange_rejected: true, recoverable: true };
}
