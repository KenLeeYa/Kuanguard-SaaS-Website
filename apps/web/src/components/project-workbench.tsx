"use client";

import { useState, type ReactNode } from "react";
import { confirmFormNavigation, dateTime, items, useResource, useSession, type Row } from "@/lib/api";
import { useWorkspaceParam } from "@/lib/workspace-state";
import { timestamp } from "@/lib/datetime";
import { serviceName } from "@/lib/catalog";
import { ResourcePanel } from "./customer";
import { ButtonLink, Card, DataTable, ErrorState, Loading, Notice, PageHeading, Status } from "./ui";
import { ProjectTasks, ProjectDecisions, ProjectCosts } from "./project-execution";
import { ProjectControls } from "./project-controls";
import { QualitySummary } from "./report-quality";
import { EndpointProject } from "./endpoint-project";

type Forms = { renderCreate: (reload: () => void) => ReactNode; renderSchedule: (batches: Row[], reload: () => void) => ReactNode };
const aliases: Record<string, string> = { "批次": "工作包與批次", "工作包": "工作包與批次", "待辦": "待辦與派工", "派工排程": "待辦與派工", "新增批次": "工作包與批次", "會議決議": "討論與紀錄", "額度與批次控制": "範圍與授權" };
const inspection = (batch: Row) => !["PHISHING", "TRAINING"].includes(batch.service_code);
const latest = (rows: Row[]) => [...rows].sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)) || Number(b.version || 0) - Number(a.version || 0))[0];

export function ProjectWorkbench({ id, ...forms }: { id: string } & Forms) {
  return <ResourcePanel path={`/internal/projects/${id}`}>{(project, reload) => <Workbench project={project} reload={reload} {...forms} />}</ResourcePanel>;
}

function Workbench({ project, reload, renderCreate, renderSchedule }: { project: Row; reload: () => void } & Forms) {
  const { session } = useSession();
  const [requested, setTab] = useWorkspaceParam("tab", "總覽");
  const [batchId, setBatchId] = useWorkspaceParam("batch", "");
  const [form, setForm] = useState("");
  const journey = useResource(`/internal/projects/${project.id}/journey`);
  const roles = session?.roles || [];
  const pm = roles.includes("pm");
  const tabs = ["總覽", "範圍與授權", "工作包與批次", "待辦與派工", "結果與證據", ...(session?.development && !session.delegated && roles.some(role => ["pm", "engineer", "reviewer"].includes(role)) ? ["端點健診"] : []), "報告與驗收", ...(roles.some(role => ["pm", "finance"].includes(role)) ? ["工時與成本"] : []), "討論與紀錄"];
  const resolved = aliases[requested] || requested;
  const tab = tabs.includes(resolved) ? resolved : "總覽";
  const batches = items(project.batches);
  const selected = batches.find(batch => batch.id === batchId);
  const first = batches.find(batch => !["cancelled", "delivered"].includes(batch.status));
  function refresh() { reload(); journey.reload(); }
  function selectForm(value: string) { if (confirmFormNavigation()) setForm(form === value ? "" : value); }
  const primary = first && inspection(first) && first.status === "awaiting_review" && roles.includes("reviewer") && first.reviewer_id === session?.user.id && (!project.requires_independent_review || first.engineer_id !== session?.user.id)
    ? { label: "下一步：覆核待審批次", href: `/admin/review?batch=${first.id}` }
    : first && inspection(first) && ["approved", "delivered"].includes(first.status) && roles.includes("reviewer") && first.reviewed_by === session?.user.id && (!project.requires_independent_review || first.engineer_id !== session?.user.id)
      ? { label: "下一步：核對報告與發布", href: `/admin/reports?batch=${first.id}` }
      : first && inspection(first) && first.engineer_id === session?.user.id && roles.includes("engineer") && !["approved", "delivered", "cancelled"].includes(first.status)
        ? { label: "下一步：預覽檢測結果", href: `/admin/imports?batch=${first.id}` }
        : { label: "下一步：查看範圍與派工", href: `/admin/projects/${project.id}?tab=${encodeURIComponent("待辦與派工")}` };
  return <div className="section-stack project-workbench">
    <PageHeading title={project.name} eyebrow="PROJECT WORKBENCH" description={`${project.company_name} · ${project.year} 年度`} action={<ButtonLink href={primary.href}>{primary.label}</ButtonLink>} />
    <Card title="專案交付情境"><dl className="detail-list"><dt>客戶</dt><dd>{project.company_name}</dd><dt>合約</dt><dd>{journey.data?.contract ? `${journey.data.contract.title} · v${journey.data.contract.version}` : journey.loading ? "讀取中" : journey.error ? "未取得" : "尚未關聯合約"}</dd><dt>專案 PM／客戶窗口</dt><dd>{project.pm_name || "尚無專案 PM 欄位資料"}／{project.contact_name || "尚無專案窗口欄位資料"}</dd><dt>安排交付期限</dt><dd>{batches.some(b => b.end_at) ? dateTime(batches.map(b => b.end_at).filter(Boolean).sort().at(-1)) : "尚未排定；不推算合約期限"}</dd></dl><div className="two-col"><p>履約：<Status value={project.status} /></p><p>報告：{items(project.reports).length} 個已發布版本</p><p>驗收：{items(project.acceptances).length ? "已有驗收紀錄，請逐批核對" : "尚無驗收紀錄"}</p><p>帳務：{journey.data?.billing.reason || "資料尚未取得"}</p></div><Notice>{project.requires_independent_review ? "合約要求不同人獨立覆核；所有操作仍由伺服器驗證。" : "依實際角色與指派執行；兼任仍保留真實操作者與稽核。"}下載報告不等於完成驗收。</Notice></Card>
    <div className="tabs" role="group" aria-label="專案工作分頁">{tabs.map(name => <button key={name} aria-pressed={tab === name} className={tab === name ? "active" : ""} onClick={() => { setTab(name); }}>{name}</button>)}</div>
    {journey.error && <ErrorState error={journey.error} retry={journey.reload} />}
    {tab === "端點健診" && <EndpointProject key={`${session?.tenant.id}:${session?.user.id}:${session?.csrf_token}:${project.id}`} batches={batches} />}
    {tab === "總覽" && <><Card title="交付主線"><p>選擇一個批次，核對每個階段的來源、缺項與負責角色。狀態僅代表系統已有證據，不取代測試授權或人工檢查。</p><label>本專案批次<select value={selected?.id || ""} onChange={event => setBatchId(event.target.value)}><option value="">選擇批次</option>{batches.map(batch => <option key={batch.id} value={batch.id}>{batch.title} · {serviceName(batch.service_code)}</option>)}</select></label>{batchId && !selected && <Notice tone="warning">找不到此專案內受權批次；未帶入其他專案資料。</Notice>}{selected ? journey.loading ? <Loading /> : journey.data && <BatchJourney batch={selected} details={items(journey.data.batches).find(b => b.id === selected.id) || {}} people={journey.data.people} project={project} roles={roles} /> : <p>尚未選擇批次。</p>}</Card><ProjectTasks project={project} internal /></>}
    {tab === "範圍與授權" && <><Card title="核定範圍與測試授權"><Notice>服務額度、核定資產範圍與測試授權是不同依據。此系統未提供測試同意文件的完整狀態時，請由 PM 核對原合約；不以有額度推定已取得掃描授權。</Notice><DataTable title="各批次範圍版本" rows={batches} columns={[{ key: "title", title: "批次" }, { key: "scope_version", title: "範圍版本" }, { key: "planned_assets", title: "核定資產", render: b => <details><summary>{b.planned_assets?.length ?? "未取得"} 個資產</summary><p className="preserve-lines">{(b.planned_assets || []).join("\n")}</p></details> }]} /></Card>{roles.some(role => ["pm", "engineer"].includes(role)) && <ProjectControls project={project} reload={refresh} />}</>}
    {tab === "工作包與批次" && <><Card title="七服務工作包" aside={pm && <button className="button button-secondary" onClick={() => selectForm("create")}>新增批次</button>}><DataTable title="核定工作包" rows={items(project.work_packages)} columns={[{ key: "service_code", title: "服務", render: row => serviceName(row.service_code) }, { key: "allowance", title: "工作包額度" }, { key: "status", title: "履約", render: row => <Status value={row.status} /> }]} /></Card>{form === "create" && pm && renderCreate(refresh)}<Card title="執行批次"><DataTable title="專案批次" rows={batches} columns={[{ key: "title", title: "批次" }, { key: "service_code", title: "服務", render: b => serviceName(b.service_code) }, { key: "status", title: "階段", render: b => <Status value={b.status} /> }, { key: "scope_version", title: "範圍版本" }, { key: "action", title: "連續處理", render: b => <ButtonLink secondary href={`/admin/projects/${project.id}?tab=${encodeURIComponent("總覽")}&batch=${b.id}`}>核對交付主線</ButtonLink> }]} /></Card></>}
    {tab === "待辦與派工" && <><Card title="排程與資源" aside={pm && <button className="button button-secondary" onClick={() => selectForm("schedule")}>安排／調整時段</button>}><ScheduleList batches={batches} people={journey.data?.people || {}} /><Notice>顯示 Asia/Taipei。未排程保持未知；操作表單提供非拖曳替代。伺服器重新核對人員、設備容量、資格及交通緩衝，客戶時間限制請先查閱變更與會議決議。</Notice></Card>{form === "schedule" && pm && renderSchedule(batches, refresh)}<ProjectTasks project={project} internal /></>}
    {tab === "結果與證據" && <Card title="批次結果與證據"><Notice>檢測服務由匯入預覽進入技術覆核；社交演練與訓練沿用其管理流程。下列入口保留批次情境。</Notice><DataTable title="結果來源" rows={batches} columns={[{ key: "title", title: "批次" }, { key: "service_code", title: "服務", render: b => serviceName(b.service_code) }, { key: "action", title: "處理", render: b => <div className="actions">{inspection(b) ? <><JourneyAction href={`/admin/imports?batch=${b.id}`} roles={roles} batch={b} independent={!!project.requires_independent_review}>匯入與差異預覽</JourneyAction><JourneyAction href={`/admin/review?batch=${b.id}`} roles={roles} batch={b} independent={!!project.requires_independent_review}>結果與證據</JourneyAction></> : <ServiceAction batch={b} roles={roles} />}</div> }]} /></Card>}
    {tab === "報告與驗收" && <><Card title="產製與發布"><DataTable title="報告批次" rows={batches.filter(inspection)} columns={[{ key: "title", title: "批次" }, { key: "status", title: "履約", render: b => <Status value={b.status} /> }, { key: "report", title: "品質與正式版本", render: b => <JourneyAction href={`/admin/reports?batch=${b.id}`} roles={roles} batch={b} independent={!!project.requires_independent_review}>核對 QA 與發布條件</JourneyAction> }]} /></Card><Card title="正式報告版本"><DataTable title="專案發布歷史" rows={items(project.reports)} columns={[{ key: "title", title: "批次" }, { key: "version", title: "版本" }, { key: "superseded", title: "版本用途", render: row => row.superseded ? "歷史版" : "目前正式版" }, { key: "created_at", title: "發布時間", render: row => dateTime(row.created_at) }, { key: "note", title: "交付／更正說明" }]} /></Card><Card title="客戶驗收紀錄"><Notice>驗收採客戶明確確認，下載及報告產製不會自動建立驗收。</Notice><DataTable title="驗收" rows={items(project.acceptances)} columns={[{ key: "batch_id", title: "批次", render: row => batches.find(b => b.id === row.batch_id)?.title || "專案層級" }, { key: "decision", title: "驗收結論", render: row => <Status value={row.decision} /> }, { key: "comment", title: "說明" }, { key: "created_at", title: "確認時間", render: row => dateTime(row.created_at) }]} /></Card></>}
    {tab === "工時與成本" && <ProjectCosts projectId={project.id} />}
    {tab === "討論與紀錄" && <><ProjectDecisions project={project} internal /><Card title="專案討論"><DataTable title="討論歷史" rows={items(project.comments)} columns={[{ key: "text", title: "內容", render: row => <p className="preserve-lines">{row.text}</p> }, { key: "visibility", title: "可見性", render: row => row.visibility === "customer" ? "客戶可見" : "僅內部" }, { key: "created_at", title: "時間", render: row => dateTime(row.created_at) }]} /></Card></>}
  </div>;
}

function BatchJourney({ batch, details, people, project, roles }: { batch: Row; details: Row; people: Row; project: Row; roles: string[] }) {
  const job = latest(items(details.jobs));
  const snapshot = latest(items(details.snapshots));
  const published = items(details.publications);
  const imported = items(details.sources).filter(source => source.status === "committed");
  const approved = ["approved", "delivered"].includes(batch.status) && !!batch.reviewed_by;
  const engineer = people?.[batch.engineer_id] || "待指派工程師";
  const reviewer = people?.[batch.reviewer_id] || "待指派覆核者";
  const scope = batch.planned_assets || [];
  const covered = items(details.coverage).filter(row => row.status === "completed").length;
  const steps = [
    { id: "scope", title: "就緒與授權", evidence: `${scope.length} 個核定資產 · 範圍 v${batch.scope_version}`, missing: "PM 仍須核對合約測試授權與客戶可用時段", owner: "PM", href: `/admin/projects/${project.id}?tab=${encodeURIComponent("範圍與授權")}`, action: "核對範圍與授權" },
    { id: "execution", title: "執行與派工", evidence: batch.start_at && batch.engineer_id ? `已安排 ${dateTime(batch.start_at)}` : "尚未完成時段與人員指派", missing: batch.start_at && batch.engineer_id ? "實際執行完成以來源證據確認" : "缺少排程或工程師", owner: engineer, href: `/admin/projects/${project.id}?tab=${encodeURIComponent("待辦與派工")}`, action: "查看排程" },
    { id: "import", title: "匯入與差異", evidence: `${imported.length} 份已提交來源`, missing: imported.length ? `覆蓋紀錄：${covered}/${scope.length}；未覆蓋與錯誤需逐項核對` : "尚無已提交檢測來源", owner: engineer, href: `/admin/imports?batch=${batch.id}`, action: "預覽與修正匯入" },
    { id: "review", title: "技術覆核", evidence: approved ? `已記錄核定 ${dateTime(batch.reviewed_at)}` : batch.status === "awaiting_review" ? "等待指定覆核者" : "尚未核定", missing: approved ? "更正後需重新覆核" : "需提交來源與指定覆核者核對", owner: reviewer, href: `/admin/review?batch=${batch.id}`, action: "核對證據與覆核" },
    { id: "snapshot", title: "核定快照", evidence: snapshot ? `不可變版本 v${snapshot.version}` : "尚無核定快照", missing: snapshot ? "新更正使用新版本，不覆寫舊版" : "覆核核定後產製報告時建立", owner: reviewer, href: `/admin/reports?batch=${batch.id}`, action: "核對快照與產製" },
    { id: "qa", title: "報告品質", evidence: job ? `工作狀態：${job.status === "completed" ? "產製完成" : job.status === "failed" ? "產製失敗" : "等待／產製中"}` : "尚無產製工作", missing: "自動檢核與人工逐頁檢視分開確認", owner: reviewer, href: `/admin/reports?batch=${batch.id}`, action: "查看 QA" },
    { id: "publish", title: "正式交付", evidence: published.length ? `${published.length} 個已發布版本` : "尚未發布給客戶", missing: published.length ? "請另核對客戶驗收與修補／複測" : "完成產製、品質核對及人工確認後發布", owner: reviewer, href: `/admin/reports?batch=${batch.id}`, action: "核對發布與交付" },
  ];
  if (!inspection(batch)) return <Notice><ServiceAction batch={batch} roles={roles} />此服務不套用弱點匯入與技術覆核鏈。</Notice>;
  return <div className="section-stack section-gap"><DataTable search={false} title={`${batch.title} 的連續交付階段`} rows={steps} columns={[{ key: "title", title: "階段" }, { key: "evidence", title: "已有依據" }, { key: "missing", title: "缺項與確認事項" }, { key: "owner", title: "負責人" }, { key: "action", title: "下一步", render: row => <JourneyAction href={row.href} roles={roles} batch={batch} independent={!!project.requires_independent_review}>{row.action}</JourneyAction> }]} />{job && <QualitySummary job={job} />}<details><summary>來源與覆蓋明細</summary><DataTable title="實際來源" rows={items(details.sources)} columns={[{ key: "filename", title: "來源" }, { key: "status", title: "狀態", render: row => <Status value={row.status} /> }, { key: "parser_version", title: "解析版本" }]} /><DataTable title="覆蓋紀錄" rows={items(details.coverage)} columns={[{ key: "asset", title: "核定資產" }, { key: "status", title: "檢測證據", render: row => <Status value={row.status} /> }]} /></details><p className="form-help">角色入口不代表可執行高權限操作；後端仍檢查 {roles.includes("reviewer") ? "指定覆核者" : "角色與指派"}、批次狀態及授權。</p></div>;
}

function ScheduleList({ batches, people }: { batches: Row[]; people: Row }) {
  const [requestedMode, setMode] = useWorkspaceParam("schedule", "list");
  const mode = requestedMode === "week" ? "week" : "list";
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
  const [requestedWeek, setWeek] = useWorkspaceParam("week", today);
  const week = /^\d{4}-\d{2}-\d{2}$/.test(requestedWeek) && Number.isFinite(Date.parse(requestedWeek)) ? requestedWeek : today;
  const start = new Date(`${week}T00:00:00+08:00`).getTime();
  const rows = mode === "list" ? batches : batches.filter(b => b.start_at && timestamp(b.start_at).getTime() < start + 7 * 86400000 && timestamp(b.end_at || b.start_at).getTime() >= start);
  return <><div className="actions" role="group" aria-label="排程顯示"><button className="button button-secondary" aria-pressed={mode === "list"} onClick={() => setMode("list")}>完整清單</button><button className="button button-secondary" aria-pressed={mode === "week"} onClick={() => setMode("week")}>七日清單</button>{mode === "week" && <label>開始日（Asia/Taipei）<input type="date" value={week} onChange={event => setWeek(event.target.value)} /></label>}</div><DataTable title={mode === "week" ? `${week} 起七日排程（含跨日）` : "全部批次排程"} rows={rows} columns={[{ key: "title", title: "批次" }, { key: "original_start_at", title: "原訂開始", render: b => b.original_start_at ? dateTime(b.original_start_at) : "尚無原訂紀錄" }, { key: "start_at", title: "目前開始", render: b => b.start_at ? dateTime(b.start_at) : "未安排" }, { key: "end_at", title: "目前結束", render: b => b.end_at ? dateTime(b.end_at) : "未安排" }, { key: "engineer_id", title: "工程師", render: b => people[b.engineer_id] || "待指派" }, { key: "reviewer_id", title: "覆核者", render: b => people[b.reviewer_id] || "待指派" }, { key: "equipment", title: "設備／工具" }]} /><p className="form-help">清單依實際排程顯示；未排程批次僅出現在完整清單。此處未記錄實際完工時間，不把排程結束當成實際完工。</p></>;
}

function JourneyAction({ href, roles, batch, independent, children }: { href: string; roles: string[]; batch: Row; independent: boolean; children: ReactNode }) {
  const { session } = useSession();
  const userId = session?.user.id;
  let available = roles.some(role => ["pm", "engineer", "reviewer"].includes(role));
  let reason = "由具權限的指派人員處理";
  if (href.startsWith("/admin/imports")) {
    available = roles.includes("engineer") && batch.engineer_id === userId && !["approved", "delivered", "cancelled"].includes(batch.status);
    reason = ["approved", "delivered", "cancelled"].includes(batch.status) ? "批次已鎖定；更正需由 PM 處理" : "由本批次指派工程師匯入";
  } else if (href.startsWith("/admin/review")) {
    available = roles.includes("reviewer") && batch.reviewer_id === userId && batch.status === "awaiting_review" && (!independent || batch.engineer_id !== userId);
    reason = batch.status === "awaiting_review" ? "由符合獨立覆核政策的指派覆核者處理" : "尚非待覆核狀態；請核對前置階段";
  } else if (href.startsWith("/admin/reports")) {
    available = roles.includes("reviewer") && batch.reviewed_by === userId && ["approved", "delivered"].includes(batch.status) && (!independent || batch.engineer_id !== userId);
    reason = "核定覆核者於核定後產製／發布；既有 QA 摘要可於交付主線查看";
  }
  return available ? <ButtonLink secondary href={href}>{children}</ButtonLink> : <span>{reason}</span>;
}
function ServiceAction({ batch, roles }: { batch: Row; roles: string[] }) {
  if (batch.service_code === "TRAINING" && roles.includes("pm")) return <ButtonLink secondary href="/admin/training">教育訓練席次與履約</ButtonLink>;
  if (batch.service_code === "PHISHING" && roles.includes("campaign_manager")) return <ButtonLink secondary href="/phishing/campaigns">社交演練授權與活動</ButtonLink>;
  return <span>{serviceName(batch.service_code)}：由客戶活動／訓練管理者處理授權範圍與執行，本專案保留履約紀錄。</span>;
}
