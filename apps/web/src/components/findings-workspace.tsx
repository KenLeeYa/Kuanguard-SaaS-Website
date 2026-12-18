"use client";
import { useEffect, useRef, useState } from "react";
import "./workspace-tables.css";
import Link from "./guarded-link";
import { dateTime, items, useResource, useSession, type Row } from "@/lib/api";
import { useWorkspaceParam, useWorkspacePreferences } from "@/lib/workspace-state";
import { CheckStatus, DataTable, ErrorState, Loading, Notice, Severity, Status, type Column } from "./ui";

const severities = ["Critical", "High", "Medium", "Low", "Informational", "Unknown"];
const services = ["VA", "WVA", "SHC", "PT", "SOURCE", "PHISHING", "TRAINING"];
const states = ["open"];
const stateLabels: Record<string, string> = { open: "待處理" };
const safe = (value: string, allowed: string[]) => allowed.includes(value) ? value : "";
type FindingMemory = { query: string; draft: string; asset: string; scroll: number };
// Sensitive search context never leaves this module's memory. Any identity/session change
// discards every prior entry synchronously, before constructing a new API request.
let memoryIdentity = "";
const findingMemory = new Map<string, FindingMemory>();
const emptyMemory = (): FindingMemory => ({ query: "", draft: "", asset: "", scroll: 0 });

export function FindingsWorkspace({ customer = false, batchId = "", endpoint, title = "弱點與資產" }: { customer?: boolean; batchId?: string; endpoint?: string; title?: string }) {
  const { session } = useSession();
  const scope = `${session?.tenant.id}:${session?.user.id}:${session?.partner_id}:${session?.delegated}:${session?.csrf_token}`;
  if (memoryIdentity !== scope) { findingMemory.clear(); memoryIdentity = scope; }
  const context = `${scope}:${endpoint || (customer ? "customer" : "internal")}:${batchId}`;
  const [memoryState, setMemoryState] = useState<{ context: string; value: FindingMemory }>(() => ({ context, value: findingMemory.get(context) || emptyMemory() }));
  const memory = memoryState.context === context ? memoryState.value : findingMemory.get(context) || emptyMemory();
  const updateMemory = (update: Partial<FindingMemory>) => {
    const next = { ...(findingMemory.get(context) || memory), ...update };
    findingMemory.set(context, next); setMemoryState({ context, value: next });
  };
  const query = memory.query, draft = memory.draft, asset = memory.asset;
  const setQuery = (value: string) => updateMemory({ query: value });
  const setDraft = (value: string) => updateMemory({ draft: value });
  const setAsset = (value: string) => updateMemory({ asset: value });
  const [layoutValue, setLayout] = useWorkspaceParam("layout", "findings");
  const layout = layoutValue === "assets" ? "assets" : "findings";
  const [severityValue, setSeverity] = useWorkspaceParam("severity");
  const severity = safe(severityValue, severities);
  const [statusValue, setStatus] = useWorkspaceParam("status");
  const status = safe(statusValue, states);
  const [serviceValue, setService] = useWorkspaceParam("service");
  const service = safe(serviceValue, services);
  const [pageValue, setPage] = useWorkspaceParam("page", "1");
  const page = /^\d+$/.test(pageValue) ? Math.max(1, Math.min(100000, Number(pageValue))) : 1;
  const [sortValue, setSort] = useWorkspaceParam("sort", "created_at");
  const sort = layout === "assets" ? "asset" : ["created_at", "asset", "severity", "title", "status"].includes(sortValue) ? sortValue : "created_at";
  const [orderValue, setOrder] = useWorkspaceParam("order", "desc");
  const order = orderValue === "asc" ? "asc" : "desc";
  const [selection, setSelection] = useState<{ context: string; row: Row } | null>(null);
  const selected = selection?.context === context ? selection.row : null;
  const setSelected = (row: Row | null) => setSelection(row ? { context, row } : null);
  const dialog = useRef<HTMLDialogElement>(null);
  const [preferences, save] = useWorkspacePreferences(customer ? "customer-findings" : "internal-findings", {
    severity: ["", ...severities], status: ["", ...states], service: ["", ...services], layout: ["findings", "assets"], density: ["comfortable", "compact"],
    ...Object.fromEntries(["severity", "title", "asset", "service_code", "check_status", "status", "owner", "due_at", "updated_at"].map(key => [`column:${key}`, ["visible", "hidden"]])),
  });
  const params = new URLSearchParams({ page: String(page), page_size: "20", q: query, sort, order, view: layout });
  if (batchId) params.set("batch_id", batchId);
  if (severity) params.set("severity", severity);
  if (status) params.set("status", status);
  if (service) params.set("service_code", service);
  if (asset) params.set("asset", asset);
  const base = endpoint || (customer ? "/customer/findings" : "/internal/findings");
  const resource = useResource(`${base}${base.includes("?") ? "&" : "?"}${params}`);
  useEffect(() => { dialog.current?.close(); }, [context]);
  const restorePosition = useRef(true);
  useEffect(() => { restorePosition.current = true; }, [context]);
  useEffect(() => {
    if (resource.loading || !resource.data || !restorePosition.current) return;
    restorePosition.current = false;
    const saved = findingMemory.get(context)?.scroll;
    if (saved) requestAnimationFrame(() => window.scrollTo({ top: saved }));
  }, [resource.loading, resource.data, context]);
  useEffect(() => {
    const rememberPosition = () => {
      if (memoryIdentity !== scope || restorePosition.current) return;
      const value = findingMemory.get(context) || memory;
      findingMemory.set(context, { ...value, scroll: window.scrollY });
    };
    window.addEventListener("scroll", rememberPosition, { passive: true });
    return () => window.removeEventListener("scroll", rememberPosition);
  }, [context]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (selected) dialog.current?.showModal(); }, [selected]);
  const change = (setter: (v: string) => void, value: string) => { setter(value); setPage("1"); };
  const columns: Column[] = [
    { key: "severity", title: "風險", render: r => <Severity value={r.severity} /> },
    { key: "title", title: "弱點名稱", render: r => <button type="button" className="text-link" onClick={() => setSelected(r)}>{r.title || "尚未命名"}</button> },
    { key: "asset", title: "資產／位置", render: r => <>{r.asset}<small>{r.location || r.port || ""}</small></> },
    { key: "service_code", title: "服務", render: r => r.service_code || "未取得" },
    { key: "check_status", title: "檢核狀態", render: r => <CheckStatus serviceCode={r.service_code} value={r.check_status} /> },
    { key: "status", title: "改善狀態", render: r => stateLabels[r.status] || <Status value={r.status} /> },
    { key: "owner", title: "負責人", render: r => r.owner_name || r.assignee_name || "尚未提供" },
    { key: "due_at", title: "期限", render: r => r.due_at ? dateTime(r.due_at) : "尚未安排" },
    { key: "updated_at", title: "更新時間", render: r => r.updated_at ? dateTime(r.updated_at) : "尚未提供" },
  ];
  const shown = columns.filter(c => preferences[`column:${c.key}`] !== "hidden");
  const assetColumns: Column[] = [
    { key: "asset", title: "資產", render: r => <button type="button" className="text-link" onClick={() => { setAsset(r.asset); setLayout("findings"); setPage("1"); }}>{r.asset}</button> },
    { key: "severity", title: "最高風險", render: r => <Severity value={r.severity} /> },
    { key: "instance_count", title: "弱點實例" }, { key: "type_count", title: "弱點種類" },
    { key: "services", title: "服務", render: r => Array.isArray(r.services) ? r.services.join("、") : "未取得" },
    { key: "statuses", title: "改善狀態", render: r => Array.isArray(r.statuses) ? r.statuses.map((s: string) => <span key={s}>{stateLabels[s] || "狀態待確認"} </span>) : "未取得" },
  ];
  return <div className="section-stack findings-workspace" data-density={preferences.density || "comfortable"}>
    <div className="actions" role="group" aria-label="弱點檢視方式"><button type="button" className="button button-secondary" aria-pressed={layout === "findings"} onClick={() => change(setLayout, "findings")}>弱點優先</button><button type="button" className="button button-secondary" aria-pressed={layout === "assets"} onClick={() => { setAsset(""); change(setLayout, "assets"); }}>資產優先</button></div>
    <form data-form-state="ignore" className="table-toolbar" onSubmit={e => { e.preventDefault(); setQuery(draft); setPage("1"); }}><label>搜尋所有授權結果<input value={draft} maxLength={120} onChange={e => setDraft(e.target.value)} /></label><button type="submit" className="button">搜尋</button><label>風險<select value={severity} onChange={e => change(setSeverity, e.target.value)}><option value="">全部風險</option>{severities.map(s => <option key={s}>{s}</option>)}</select></label><label>改善狀態<select value={status} onChange={e => change(setStatus, e.target.value)}><option value="">全部狀態</option>{states.map(s => <option key={s} value={s}>{stateLabels[s]}</option>)}</select></label><label>服務<select value={service} onChange={e => change(setService, e.target.value)}><option value="">全部服務</option>{services.map(s => <option key={s}>{s}</option>)}</select></label></form>
    {asset && <Notice>目前資產：{asset} <button type="button" className="button button-secondary" onClick={() => { setAsset(""); setPage("1"); }}>清除資產限制</button></Notice>}
    <details><summary>排序、欄位及保存檢視</summary><div className="form-grid"><label>排序<select disabled={layout === "assets"} value={sort} onChange={e => change(setSort, e.target.value)}>{layout === "assets" ? <option value="asset">資產</option> : <><option value="created_at">建立時間</option><option value="severity">風險</option><option value="asset">資產</option><option value="title">名稱</option><option value="status">狀態</option></>}</select></label><label>順序<select value={order} onChange={e => change(setOrder, e.target.value)}><option value="desc">遞減</option><option value="asc">遞增</option></select></label><label>資料密度<select value={preferences.density || "comfortable"} onChange={e => save({ ...preferences, density: e.target.value })}><option value="comfortable">舒適</option><option value="compact">緊湊</option></select></label></div><div className="actions">{columns.map(c => <label key={c.key}><input type="checkbox" checked={shown.some(v => v.key === c.key)} disabled={shown.length === 1 && shown[0].key === c.key} onChange={e => save({ ...preferences, [`column:${c.key}`]: e.target.checked ? "visible" : "hidden" })} />{c.title}</label>)}</div><div className="actions"><button type="button" className="button button-secondary" onClick={() => save({ ...preferences, severity, status, service, layout })}>保存目前篩選</button><button type="button" className="button button-secondary" onClick={() => { setSeverity(preferences.severity || ""); setStatus(preferences.status || ""); setService(preferences.service || ""); setLayout(preferences.layout || "findings"); setAsset(""); setQuery(""); setDraft(""); setPage("1"); }}>套用已保存篩選</button></div><p className="form-help">只保存風險、狀態、服務、欄位與密度偏好；搜尋文字、資產和證據不寫入網址或瀏覽器儲存。返回列表可由目前登入期間的記憶體還原搜尋、資產及位置；切換身份或客戶後清除。</p></details>
    <p className="form-help">{customer ? "範圍：目前授權專案的已發布版本。" : "範圍：目前受權專案／批次。"}所有篩選在伺服器分頁前套用。統計：{resource.data?.total_types ?? "未取得"} 種 · {resource.data?.total_instances ?? "未取得"} 實例 · {resource.data?.total_assets ?? "未取得"} 資產。{resource.data?.untyped_instances ? `${resource.data.untyped_instances} 筆缺來源 ID，未計入種類數。` : ""}未檢測不表示安全；不同範圍與版本不可直接比較。</p>
    {resource.loading ? <Loading /> : resource.error ? <ErrorState error={resource.error} retry={resource.reload} /> : <DataTable rows={items(resource.data)} columns={layout === "assets" ? assetColumns : shown.length ? shown : columns.slice(0, 1)} title={title} total={resource.data?.total} page={page} onPage={p => setPage(String(p))} search={false} />}
    <dialog ref={dialog} className="finding-dialog" aria-labelledby="finding-dialog-title" onClose={() => setSelected(null)}><div className="section-stack"><div className="actions"><h2 id="finding-dialog-title">{selected?.title || "弱點詳情"}</h2><button type="button" className="button button-secondary" onClick={() => dialog.current?.close()}>關閉詳情</button></div>{selected && <><p><Severity value={selected.severity} /> · {selected.asset} · {selected.service_code || "服務未取得"}</p><p>改善狀態：{stateLabels[selected.status] || "狀態待確認"}；客戶回覆不等於技術驗證修復。</p>{selected.service_code === "SHC" && <p>檢核狀態：<CheckStatus serviceCode={selected.service_code} value={selected.check_status} /></p>}<h3>說明</h3><p className="preserve-lines">{selected.description || "尚未提供"}</p><h3>修補建議</h3><p className="preserve-lines">{selected.solution || "尚未提供"}</p>{!customer && <details><summary>證據與來源</summary><pre className="evidence-text">{selected.evidence || "尚未提供證據"}</pre><p>來源：{selected.source_id || selected.source_import_id || "尚未提供"}</p></details>}{customer && <Link className="button" href={`/findings/${encodeURIComponent(selected.id)}`}>回覆修補／申請複測</Link>}</>}</div></dialog>
  </div>;
}
