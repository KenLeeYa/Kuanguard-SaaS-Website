"use client";

import { useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "./guarded-link";
import { confirmFormNavigation, dateTime, useResource, useSession, type Row } from "@/lib/api";
import { timestamp } from "@/lib/datetime";
import { Card, DataTable, Empty, ErrorState, Loading, Metric, Notice, PageHeading, Status } from "./ui";

type WorkItem = { id: string; kind: string; title: string; href: string; action: string; customer: string | null; project: string | null; owner: string | null; due_at: string | null; blocker: string | null };
type Insight = { id: string; title: string; basis: string; total: number; groups: { bucket: string; count: number }[]; rows: Row[]; missing?: string | null };
type Workbench = { view: string; tenant_name: string; updated_at: string; scope: string; total: number; blocked: number; overdue: number; tasks: WorkItem[]; chart: { kind: string; count: number }[]; unavailable: string[]; progress?: Row[]; insights?: Insight[] };
const titles: Record<string, string> = { pm: "專案管理工作台", sales: "業務工作台", engineer: "我的工程工作", reviewer: "我的覆核工作", finance: "財務工作台", customer: "我的服務與交付", platform: "平台營運工作台" };

export function RoleWorkbench({ audience = "internal" }: { audience?: "internal" | "customer" | "platform" }) {
  const { session } = useSession();
  const params = useSearchParams();
  const view = params.get("view") || "all";
  const role = view === "all" ? ["pm", "engineer", "reviewer", "finance"].find(value => session?.roles.includes(value)) : view;
  const effectiveAudience = audience === "internal" && (role === "platform_admin" || (!role && session?.platform_admin)) ? "platform" : audience;
  const validView = ["pm", "sales", "engineer", "reviewer", "finance"].includes(role || "") ? role : "all";
  const resource = useResource<Workbench>(`/${effectiveAudience}/workbench${effectiveAudience === "internal" ? `?view=${validView}` : ""}`);
  if (resource.loading) return <Loading />;
  if (resource.error) return <ErrorState error={resource.error} retry={resource.reload} />;
  if (!resource.data) return <Empty title="尚未取得工作台" />;
  return <WorkbenchContents key={`${session?.tenant.id}:${session?.user.id}:${resource.data.view}`} data={resource.data} reload={resource.reload} />;
}

function WorkbenchContents({ data, reload }: { data: Workbench; reload: () => void }) {
  const params = useSearchParams();
  const kind = data.chart.some(row => row.kind === params.get("kind")) ? params.get("kind") : null;
  const urgency = ["all", "blocked", "overdue"].includes(params.get("urgency") || "") ? params.get("urgency")! : "all";
  const now = timestamp(data.updated_at).getTime();
  const filtered = data.tasks.filter(row => (!kind || row.kind === kind) && (urgency === "all" || (urgency === "blocked" ? !!row.blocker : !!row.due_at && timestamp(row.due_at).getTime() < now)));
  const rawPage = params.get("page") || "1";
  const page = Math.min(Math.max(1, Math.ceil(filtered.length / 20)), /^\d{1,6}$/.test(rawPage) ? Math.max(1, Number(rawPage)) : 1);
  const update = (key: "kind" | "urgency" | "page", value: string | null) => {
    if (!confirmFormNavigation()) return;
    const url = new URL(window.location.href);
    if (value) url.searchParams.set(key, value); else url.searchParams.delete(key);
    if (key !== "page") url.searchParams.delete("page");
    window.history.pushState(null, "", url.pathname + url.search);
  };
  const applyKind = (value: string | null) => update("kind", value);
  return <>
    <PageHeading eyebrow={data.tenant_name} title={titles[data.view] || "我的工作"} description={`更新於 ${dateTime(data.updated_at)} · 時區 Asia/Taipei`} action={<button type="button" className="button button-secondary" onClick={reload}>重新整理</button>} />
    {data.view === "pm" && <p><Link className="button button-secondary" href="/admin/overview?view=sales">查看業務待辦</Link></p>}
    {data.view === "sales" && <p><Link className="button button-secondary" href="/admin/overview?view=pm">查看專案待辦</Link></p>}
    <div className="metrics"><Metric label="目前待辦" value={data.total} detail="本次已授權資料集的工作項目數" /><Metric label="有阻塞條件" value={data.blocked} detail="檢查缺漏條件後接續處理" /><Metric label="已超過期限" value={data.overdue} detail="僅計入已有明確期限的待辦" /></div>
    <Card title="工作分布與處理優先順序"><p>{data.scope}。分母為 {data.total} 筆工作項目；同一批次可能有多個不同待辦，不代表專案數或安全分數。</p>
      {data.chart.length ? <><ul className="workbench-chart" aria-label="待辦類型分布">{data.chart.map(bar => <li key={bar.kind}><button type="button" className="button button-secondary" aria-pressed={kind === bar.kind} onClick={() => applyKind(kind === bar.kind ? null : bar.kind)}>{bar.kind}：{bar.count} / {data.total}</button><meter min={0} max={Math.max(data.total, 1)} value={bar.count} aria-label={`${bar.kind} ${bar.count} 筆，共 ${data.total} 筆`} style={{ display: "block", width: "100%", height: "1.5rem" }} /></li>)}</ul><details><summary>查看圖表等價資料表</summary><DataTable title="工作分布資料" rows={data.chart} search={false} columns={[{ key: "kind", title: "工作類型" }, { key: "count", title: "筆數" }, { key: "denominator", title: "分母", render: () => data.total }, { key: "filter", title: "查看同範圍明細", render: row => <button type="button" className="button button-secondary" onClick={() => applyKind(row.kind)}>篩選此類型</button> }]} /></details></> : <Empty title="目前沒有這類待辦">這表示目前授權工作清單為零，不代表已完成全部服務或沒有風險。</Empty>}
    </Card>
    <Card title="接下來要處理的事"><div className="table-toolbar"><label>優先條件<select aria-label="待辦優先條件" value={urgency} onChange={event => update("urgency", event.target.value)}><option value="all">全部待辦</option><option value="blocked">有阻塞條件</option><option value="overdue">已超過期限</option></select></label>{kind && <button type="button" className="button button-secondary" onClick={() => applyKind(null)}>清除類型篩選：{kind}</button>}</div><p role="status">符合 {filtered.length} 筆 / 全部 {data.total} 筆</p>
      <DataTable title="角色待辦" rows={filtered.slice((page - 1) * 20, page * 20)} page={page} total={filtered.length} onPage={value => update("page", String(value))} search={false} columns={[
        { key: "customer", title: "客戶" }, { key: "project", title: "專案", render: row => row.project || "非專案工作" }, { key: "kind", title: "類型" }, { key: "title", title: "待辦" },
        { key: "owner", title: "責任人", render: row => row.owner || "尚未指派／未提供" }, { key: "due_at", title: "期限", render: row => row.due_at ? dateTime(row.due_at) : "尚未設定" },
        { key: "blocker", title: "阻塞原因", render: row => row.blocker || "未記錄阻塞；仍須執行前置檢查" }, { key: "action", title: "下一步", render: row => <Link className="button button-secondary" href={row.href}>{row.action}</Link> },
      ]} />
    </Card>
    {data.insights?.map(insight => <InsightChart key={insight.id} insight={insight} />)}
    {data.progress && <Card title="服務進度"><DataTable title="我的服務批次" rows={data.progress} columns={[{ key: "project", title: "專案" }, { key: "title", title: "服務批次" }, { key: "status", title: "目前階段", render: row => <Status value={row.status} /> }, { key: "href", title: "下一步", render: row => <Link href={row.href}>查看專案進度</Link> }]} /></Card>}
    {data.view === "customer" && <Card title="修補與複測"><div className="button-row"><Link className="button button-secondary" href="/findings">回覆修補進度</Link><Link className="button button-secondary" href="/findings">申請複測</Link><Link className="button button-secondary" href="/reports">正式報告與歷史版本</Link></div><p>文字回覆已修補、風險接受與技術驗證已修復各自記錄；下載報告不代表驗收。</p></Card>}
    {data.unavailable.map(message => <Notice key={message}>{message}</Notice>)}
  </>;
}

function InsightChart({ insight }: { insight: Insight }) {
  const [bucket, setBucket] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const choose = (value: string | null) => { setBucket(value); setPage(1); };
  const rows = insight.rows.filter(row => !bucket || row.bucket === bucket);
  return <Card title={insight.title}><p>{insight.basis}</p><Notice>各批次／版本範圍可能不同，不直接比較歷史總數，也不以數量下降推定風險降低。</Notice>
    {insight.missing && <Notice tone="warning">{insight.missing}</Notice>}
    {insight.total ? <><ul className="workbench-chart" aria-label={`${insight.title}圖表`}>{insight.groups.map(group => <li key={group.bucket}><button type="button" className="button button-secondary" aria-pressed={bucket === group.bucket} onClick={() => choose(bucket === group.bucket ? null : group.bucket)}>{group.bucket}：{group.count} / {insight.total}</button><meter min={0} max={Math.max(1, insight.total)} value={group.count} aria-label={`${group.bucket} ${group.count} 筆，共 ${insight.total} 筆`} style={{ display: "block", width: "100%", height: "1.5rem" }} /></li>)}</ul>
      <details><summary>查看{insight.title}等價資料表</summary><DataTable title={`${insight.title}統計`} rows={insight.groups} search={false} columns={[{ key: "bucket", title: "類別" }, { key: "count", title: "筆數" }, { key: "total", title: "分母", render: () => insight.total }, { key: "filter", title: "操作", render: row => <button type="button" className="button button-secondary" onClick={() => choose(row.bucket)}>查看同範圍明細</button> }]} /></details>
      {bucket && <button type="button" className="button button-secondary" onClick={() => choose(null)}>清除圖表篩選：{bucket}</button>}<p role="status">目前明細 {rows.length} 筆 / 此圖表 {insight.total} 筆</p>
      <DataTable title={`${insight.title}明細`} search={false} rows={rows.slice((page - 1) * 20, page * 20)} page={page} total={rows.length} onPage={setPage} columns={[{ key: "bucket", title: "類別" }, { key: "project", title: "專案" }, { key: "batch", title: "批次" }, { key: "title", title: "內容" }, { key: "asset", title: "資產" }, { key: "version", title: "範圍／報告版本", render: row => row.version == null ? "未取得" : `v${row.version}` }, { key: "href", title: "下一步", render: row => <Link className="button button-secondary" href={row.href}>開啟來源紀錄</Link> }]} />
    </> : <Empty title="此範圍目前沒有可呈現資料">已查詢的實例數為零；未發布或缺少範圍資料時，不代表已檢測或沒有風險。</Empty>}
  </Card>;
}
