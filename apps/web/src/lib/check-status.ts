// SHC check outcomes are distinct from remediation workflow status. Only SHC
// findings carry a check outcome; other services must not be labelled with one.
export const checkStatusLabels: Record<string, string> = {
  passed: "檢核通過",
  failed: "檢核失敗",
  not_applicable: "不適用",
  not_tested: "未檢測",
  insufficient: "證據不足",
};

export function checkStatusLabel(serviceCode: unknown, value: unknown): string | null {
  if (serviceCode !== "SHC") return null;
  return checkStatusLabels[String(value || "")] || "狀態待確認";
}
