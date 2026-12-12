export type Quality = {
  structural?: string;
  visual?: string;
  office_render?: string;
  production_ready?: boolean;
  production_blockers?: string[];
  pdf_pages?: number;
  fonts?: Record<string, unknown>;
  [key: string]: unknown;
};
type RecordValue = Record<string, unknown>;
const object = (value: unknown): RecordValue | null => value !== null && typeof value === "object" && !Array.isArray(value) ? value as RecordValue : null;
export function reportQuality(job: RecordValue): Quality | null {
  // The current API uses manifest.qa; preserve legacy shapes without creating evidence.
  for (const candidate of [object(job.manifest)?.qa, job.qa, object(job.result)?.qa]) {
    if (object(candidate)) return candidate as Quality;
  }
  return null;
}
export type QualityCheck = { label: string; state: "confirmed" | "mismatch" | "unknown"; detail: string };
export function reportChecks(job: RecordValue): QualityCheck[] {
  const manifest = object(job.manifest), snapshot = object(job.snapshot);
  const equal = (a: unknown, b: unknown): boolean => {
    if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((item, i) => equal(item, b[i]));
    const left = object(a), right = object(b);
    if (left && right) return Object.keys(left).length === Object.keys(right).length && Object.keys(left).every(key => key in right && equal(left[key], right[key]));
    return a === b;
  };
  const present = (value: unknown) => value != null && value !== "" && (!Array.isArray(value) || value.length > 0) && (!object(value) || Object.keys(object(value)!).length > 0);
  const compare = (label: string, left: unknown, right: unknown, detail: string): QualityCheck => ({ label, state: !present(left) || !present(right) ? "unknown" : equal(left, right) ? "confirmed" : "mismatch", detail });
  return [
    compare("快照與產物統計", manifest?.statistics, snapshot?.statistics, "逐欄比對產物 manifest 與核定快照；不代表人工逐頁驗證。"),
    compare("來源清單", manifest?.sources, snapshot?.sources, "比對核定來源與產製來源清單。"),
    compare("報告版本", manifest?.report_version, snapshot?.report_version, "產物版本須符合核定快照。"),
    compare("模板版本", manifest?.template_version, snapshot?.template_version, "模板識別碼須一致；缺少任一版本即未確認。"),
    { label: "範圍版本", state: snapshot?.scope_version == null ? "unknown" : "confirmed", detail: snapshot?.scope_version == null ? "快照未提供範圍版本。" : `核定快照範圍 v${snapshot.scope_version}；發布時由伺服器再比對目前範圍。` },
    { label: "必要章節與缺漏欄位", state: "unknown", detail: "目前產製器沒有逐章／逐欄檢核證據，請於人工檢視逐項確認。" },
  ];
}
export function reportStage(job: RecordValue): string {
  const queue = job.queue_status;
  if (queue === "queued" && job.status === "failed") return "已重新排隊，等待工作者接手";
  if (["queued", "pending"].includes(String(job.status))) return "已排隊";
  if (["processing", "running"].includes(String(job.status))) return "正在產製；尚未回報完成的品質證據";
  if (job.status === "failed") return "產製失敗";
  if (job.status === "completed") return reportQuality(job)?.visual === "requires_per_page_review" ? "產製完成，待人工逐頁檢視" : "產製完成，請確認發布檢核";
  return "尚未取得可靠工作階段";
}
