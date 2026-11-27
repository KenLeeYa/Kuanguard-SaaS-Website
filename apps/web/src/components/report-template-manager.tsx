"use client";

import { useEffect, useRef, useState } from "react";
import { items, useMutation, useResource, useSession } from "@/lib/api";
import { ErrorState, MutationStatus, Notice } from "./ui";

export function ReportTemplateManager({ project, service, changed }: { project: string; service: string; changed: () => void }) {
  const { session } = useSession();
  const library = useResource(project ? `/internal/report-templates?project_id=${encodeURIComponent(project)}&service_code=${service}` : null);
  const upload = useMutation(), policy = useMutation();
  const [issuer, setIssuer] = useState("");
  const [selected, setSelected] = useState("");
  const [error, setError] = useState<Error | null>(null);
  const [reading, setReading] = useState(false);
  const generation = useRef(0);
  useEffect(() => () => { generation.current++; }, []);
  const canManage = session?.roles.includes("pm");
  const rows = items(library.data);
  const pending = reading || upload.pending || policy.pending;
  async function savePolicy(kind: "issuer" | "project") {
    const prior = kind === "issuer" ? library.data?.issuer_policies?.[issuer] : library.data?.project_policy;
    const result = await policy.mutate("/internal/report-templates/policies", { project_id: project, service_code: service, scope_kind: kind,
      issuer_key: issuer, template_version_id: selected || null, expected_revision: prior?.revision || 0 });
    if (result) { changed(); library.reload(); }
  }
  return <details className="section-gap"><summary>公司與專案範本管理</summary>
    <p>專案指定版型優先；未指定時沿用出具公司預設。每次上傳建立新版本，既有版本保留。範本僅供目前企業授權的內部成員使用。</p>
    <Notice>目前用於本機 VA／WVA 草稿。Word 需先設定命名欄位、表格樣板列或整段重複區塊；任意既有文件仍需欄位配套及版面驗證。</Notice>
    {library.data?.field_contract && <details><summary>Word 欄位填寫方式</summary><p>在既有 Word 的對應位置放入以下必要欄位；findings 欄位放在同一表格樣板列，或同一個整段重複區塊，產製時依來源展開。請先移除舊客戶資料與範例結論。</p>
      <p style={{ overflowWrap: "anywhere" }}>{library.data.field_contract.required.map((field: string) => `{{${field}}}`).join("、")}</p>
      <p>其他欄位：{library.data.field_contract.scalar.map((field: string) => `{{${field}}}`).join("、")}</p>
      {library.data.field_contract.blocks && <p>整段版面：在 Word 本文以「RTF 內容控制項」包住標題、明細表及建議段落，於屬性「標籤」填入 {library.data.field_contract.blocks.join(" 或 ")}。每區塊限一組資料；不含分節、巢狀控制項、圖形、書籤、註解及註腳。空資料顯示「無來源紀錄」。</p>}</details>}
    {library.error && <ErrorState error={library.error} retry={library.reload} />}
    {library.loading && <p role="status">載入範本中…</p>}
    {library.data && <p>可用版本：{rows.length}；專案設定第 {library.data.project_policy?.revision || 0} 版。
      {library.data.project_policy ? `出具公司：${library.data.project_policy.issuer_key}；${library.data.project_policy.template_version_id ? "使用專案指定版本" : "沿用公司預設"}` : "尚未指定，使用既有六章草稿。"}</p>}
    {canManage && <><form className="form-stack" onSubmit={async e => {
      e.preventDefault(); if (pending) return;
      const data = new FormData(e.currentTarget), file = data.get("template") as File;
      const current = ++generation.current;
      setError(null); setReading(true);
      try {
        if (!file || !file.name.endsWith(".docx") || !file.size || file.size > 4 * 1024 * 1024) throw new Error("請選擇 4 MiB 以內的 DOCX。");
        const encoded = await new Promise<string>((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(",")[1]); reader.onerror = () => reject(new Error("無法讀取範本。")); reader.readAsDataURL(file); });
        if (generation.current !== current) return;
        const result = await upload.mutate("/internal/report-templates/versions", { project_id: project, service_code: service,
          issuer_key: data.get("issuer"), template_key: data.get("key"), publisher: data.get("publisher"), name: data.get("name"),
          scope_kind: data.get("scope"), filename: file.name, content_base64: encoded });
        if (result) { changed(); library.reload(); }
      } catch (e) { setError(e as Error); } finally { setReading(false); }
    }}><fieldset disabled={pending || !project} style={{ border: 0, padding: 0 }}><div className="form-grid">
      <label>公司識別碼<input name="issuer" required pattern="[a-z0-9][a-z0-9_-]{0,59}" maxLength={60} placeholder="company-a" /></label>
      <label>報告出具單位<input name="publisher" required maxLength={120} /></label>
      <label>範本識別碼<input name="key" required pattern="[a-z0-9][a-z0-9_-]{0,59}" maxLength={60} placeholder="assessment-initial" /></label>
      <label>範本名稱<input name="name" required maxLength={120} /></label>
      <label>範本歸屬<select name="scope"><option value="issuer">出具公司共用</option><option value="project">僅此客戶專案</option></select></label>
      <label>Word 範本<input name="template" type="file" accept=".docx" required /></label>
    </div><button className="button" disabled={pending || !project}>{pending ? "處理中…" : "新增範本版本"}</button></fieldset>
    <MutationStatus action={upload} /></form>
    <div className="form-stack section-gap"><label>選用出具公司<select value={issuer} disabled={pending} onChange={e => { setIssuer(e.target.value); setSelected(""); policy.clear(); }}><option value="">選擇公司</option>{Array.from(new Set(rows.map(r => r.issuer_key as string))).map(key => <option key={key} value={key}>{key}</option>)}</select></label>
      <label>選用範本版本<select value={selected} disabled={pending} onChange={e => { setSelected(e.target.value); policy.clear(); }}><option value="">專案沿用公司預設</option>{rows.filter(r => r.issuer_key === issuer).map(r => <option key={r.id} value={r.id}>{r.name} · v{r.version} · {r.project_id ? "此專案" : "公司共用"} · {r.sha256.slice(0, 8)}</option>)}</select></label>
      <div className="actions"><button className="button secondary" disabled={pending || !issuer || !selected || !!rows.find(r => r.id === selected)?.project_id} onClick={() => void savePolicy("issuer")}>設為公司預設</button>
      <button className="button" disabled={pending || !issuer || !!library.error} onClick={() => void savePolicy("project")}>儲存此專案選用</button></div>
      <MutationStatus action={policy} />
      {policy.error && <button className="button secondary" onClick={() => { policy.clear(); library.reload(); }}>重新載入選用設定</button>}
    </div></>}
    {error && <ErrorState error={error} />}
  </details>;
}
