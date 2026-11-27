"use client";
import "./workspace-tables.css";
import { useEffect, useState } from "react";
import { items, useResource, useSession, type Row } from "@/lib/api";
import { useWorkspaceParam, useWorkspacePreferences } from "@/lib/workspace-state";
import { Card, DataTable, ErrorState, Loading, Notice, type Column } from "./ui";

export const searchableLists = new Set(["/internal/projects", "/customer/projects", "/internal/findings", "/customer/findings", "/internal/leads", "/internal/quotes", "/internal/report-jobs"]);

export function ServerTable({ endpoint, columns, title }: { endpoint: string; columns: Column[]; title: string }) {
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [requestedSort, setSort] = useWorkspaceParam("sort", "created_at");
  const sort = ["created_at", "id", "status"].includes(requestedSort) ? requestedSort : "created_at";
  const [requestedOrder, setOrder] = useWorkspaceParam("order", "desc");
  const order = requestedOrder === "asc" ? "asc" : "desc";
  const [pageText, setPage] = useWorkspaceParam("page", "1");
  const page = /^\d+$/.test(pageText) ? Math.max(1, Math.min(100000, Number(pageText))) : 1;
  const [preferences, savePreferences] = useWorkspacePreferences(endpoint.split("?")[0], { density: ["comfortable", "compact"], ...Object.fromEntries(columns.map(c => [`column:${c.key}`, ["visible", "hidden"]])) });
  const visibleColumns = columns.filter(c => preferences[`column:${c.key}`] !== "hidden");
  const shown = visibleColumns.length ? visibleColumns : columns.slice(0, 1);
  const resource = useResource(`${endpoint}${endpoint.includes("?") ? "&" : "?"}page=${page}&page_size=20&q=${encodeURIComponent(query)}&sort=${sort}&order=${order}`);
  return <div data-density={preferences.density || "comfortable"}><form data-form-state="ignore" className="table-toolbar" onSubmit={e => { e.preventDefault(); setPage("1"); setQuery(draft); }}><label className="search-field">搜尋授權資料<input value={draft} maxLength={120} onChange={e => setDraft(e.target.value)} placeholder="搜尋所有頁面…" /></label><button className="button" type="submit">搜尋</button><label>排序<select value={sort} onChange={e => { setSort(e.target.value); setPage("1"); }}><option value="created_at">建立時間</option><option value="id">識別碼</option><option value="status">狀態</option></select></label><label>順序<select value={order} onChange={e => { setOrder(e.target.value); setPage("1"); }}><option value="desc">由新到舊／遞減</option><option value="asc">由舊到新／遞增</option></select></label></form><details><summary>保存欄位與密度偏好</summary><label>資料密度<select value={preferences.density || "comfortable"} onChange={e => savePreferences({ ...preferences, density: e.target.value })}><option value="comfortable">舒適</option><option value="compact">緊湊</option></select></label><div className="actions">{columns.map(c => <label key={c.key}><input type="checkbox" checked={shown.some(v => v.key === c.key)} disabled={shown.length === 1 && shown[0].key === c.key} onChange={e => savePreferences({ ...preferences, [`column:${c.key}`]: e.target.checked ? "visible" : "hidden" })} />{c.title}</label>)}</div></details><p className="form-help">搜尋目前授權的所有資料；關鍵字僅保留於此頁記憶體。欄位偏好依登入身份及客戶情境保存。</p>{resource.loading ? <Loading /> : resource.error ? <ErrorState error={resource.error} retry={resource.reload} /> : <DataTable title={title} rows={items(resource.data)} columns={shown} page={page} pageSize={20} total={resource.data?.total} onPage={p => setPage(String(p))} search={false} />}</div>;
}

export function BatchPicker({ onSelect, selected, servicesOnly = false }: { onSelect: (batch: Row | null) => void; selected: string; servicesOnly?: boolean }) {
  const [batchId, setBatchId] = useWorkspaceParam("batch");
  const linked = useResource(batchId ? `/internal/batches/${encodeURIComponent(batchId)}` : null);
  const [projectId, setProjectId] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const projects = useResource(`/internal/projects?page=${page}&page_size=20&q=${encodeURIComponent(query)}`);
  const currentProject = batchId ? linked.data?.project_id || "" : projectId;
  const detail = useResource(currentProject ? `/internal/projects/${encodeURIComponent(currentProject)}` : null);
  const blockedService = linked.data && servicesOnly && ["PHISHING", "TRAINING"].includes(linked.data.service_code);
  // The URL is a request, never authorization. Clear the prior selection while validating.
  useEffect(() => { onSelect(linked.loading || linked.error || blockedService ? null : linked.data); }, [linked.data, linked.loading, linked.error, blockedService]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="section-stack"><div className="form-grid"><label>搜尋授權專案<input value={query} maxLength={120} onChange={e => { setQuery(e.target.value); setPage(1); }} placeholder="輸入專案或公司名稱" /></label><label>選擇專案<select value={currentProject} onChange={e => { onSelect(null); setProjectId(e.target.value); setBatchId(""); }}><option value="">請選擇專案</option>{currentProject && !items(projects.data).some(p => p.id === currentProject) && <option value={currentProject}>{detail.data?.name || linked.data?.project_name || "載入授權專案…"}</option>}{items(projects.data).map(p => <option key={p.id} value={p.id}>{p.name} · {p.company_name}</option>)}</select></label></div><div className="actions"><button type="button" className="button button-secondary" disabled={page <= 1 || projects.loading} onClick={() => setPage(p => p - 1)}>上一頁專案</button><span>第 {page} 頁 · 共 {projects.data?.total ?? "未取得"} 案</span><button type="button" className="button button-secondary" disabled={projects.loading || page * 20 >= (projects.data?.total ?? 0)} onClick={() => setPage(p => p + 1)}>下一頁專案</button></div><label>執行批次<select value={selected} disabled={detail.loading || !!detail.error} onChange={e => { onSelect(null); setBatchId(e.target.value); }}><option value="">請選擇批次</option>{items(detail.data?.batches).filter(b => !servicesOnly || !["PHISHING", "TRAINING"].includes(b.service_code)).map(b => <option key={b.id} value={b.id}>{b.title} · {b.service_code}</option>)}</select></label>{[projects, detail, linked].map((r, i) => r.error && <ErrorState key={i} error={r.error} retry={r.reload} />)}{blockedService && <Notice tone="warning">此服務使用活動或教育訓練流程，不能由此處匯入。</Notice>}{linked.data && !blockedService && <div className="selection-summary"><strong>{linked.data.company_name} / {linked.data.project_name}</strong><span>{linked.data.title} · {linked.data.service_code}</span></div>}</div>;
}

export function LeadPicker({ initial = "" }: { initial?: string }) {
  const { session } = useSession();
  const [linked] = useWorkspaceParam("lead");
  const [selected, setSelected] = useState(initial || linked);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const resource = useResource(!session?.delegated ? `/internal/leads?q=${encodeURIComponent(query)}&page=${page}&page_size=20` : null);
  const detail = useResource(selected && !session?.delegated ? `/internal/leads/${encodeURIComponent(selected)}` : null);
  if (session?.delegated) return <Notice>合作夥伴可建立目前客戶報價；平台詢價需求依獨立授權管理。</Notice>;
  return <div><label>搜尋詢價需求<input value={query} onChange={e => { setQuery(e.target.value); setPage(1); }} maxLength={120} /></label><label>關聯需求（選填）<select name="lead_id" value={selected} onChange={e => setSelected(e.target.value)}><option value="">不關聯需求</option>{selected && !items(resource.data).some(r => r.id === selected) && <option value={selected}>已選需求（儲存時重新驗證）</option>}{items(resource.data).map(r => <option key={r.id} value={r.id}>{r.company} · {r.contact_name}</option>)}</select></label><div className="actions"><button type="button" className="button button-secondary" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>上一頁</button><button type="button" className="button button-secondary" disabled={page * 20 >= (resource.data?.total ?? 0)} onClick={() => setPage(p => p + 1)}>下一頁</button></div>{detail.data && <div className="selection-summary"><strong>{detail.data.company}</strong><span>窗口：{detail.data.contact_name}</span><span>需求：{detail.data.scope}</span></div>}{detail.error && <ErrorState error={detail.error} retry={detail.reload} />}{resource.error && <ErrorState error={resource.error} retry={resource.reload} />}</div>;
}

export function ImportIssues({ issues }: { issues: unknown }) {
  const rows = Array.isArray(issues) ? issues : [];
  if (!rows.length) return <>無已回報項目</>;
  return <div className="table-scroll" tabIndex={0} aria-label="匯入問題與修正方式"><table><caption>匯入問題與修正方式</caption><thead><tr><th scope="col">列／欄位</th><th scope="col">原因</th><th scope="col">建議修正</th></tr></thead><tbody>{rows.map((issue, i) => {
    const row = issue && typeof issue === "object" && !Array.isArray(issue) ? issue as Record<string, unknown> : {};
    const reason = typeof issue === "string" ? issue : String(row.message || row.reason || row.code || "資料未符合解析格式");
    const remedy = row.remedy || row.suggestion || row.fix || (/scope|範圍/i.test(reason) ? "核對已授權範圍；請 PM 修正範圍版本後重新預覽，不要逕自加入未授權資產。" : /format|parse|格式|解析/i.test(reason) ? "使用頁面列出的解析器與支援格式，修正來源檔後重新預覽。" : "核對來源列、必填欄位與內容；修正後重新預覽，確認差異再提交。" );
    return <tr key={i}><td>{row.row != null ? `第 ${String(row.row)} 列 · ` : ""}{String(row.field || row.column || "檔案層級")}</td><td>{reason}</td><td>{String(remedy)}</td></tr>;
  })}</tbody></table></div>;
}
