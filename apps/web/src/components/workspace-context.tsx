"use client";
import { useEffect, useState } from "react";
import Link from "./guarded-link";
import { items, useResource, useSession } from "@/lib/api";
import { ErrorState, Loading, Notice } from "./ui";

export function WorkspaceContext({ internal, learner }: { internal: boolean; learner: boolean }) {
  const { session } = useSession();
  const [query, setQuery] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [online, setOnline] = useState(true);
  const allowed = !learner && session?.roles.some(r => (internal ? ["pm", "engineer", "reviewer"] : ["customer_contact"]).includes(r));
  const result = useResource(allowed && query !== null ? `/${internal ? "internal" : "customer"}/projects?q=${encodeURIComponent(query)}&page=${page}&page_size=5` : null);
  useEffect(() => { const update = () => setOnline(navigator.onLine); update(); window.addEventListener("online", update); window.addEventListener("offline", update); return () => { window.removeEventListener("online", update); window.removeEventListener("offline", update); }; }, []);
  return <>{!online && <div role="status"><Notice tone="warning">目前離線。輸入暫留於本頁記憶體，尚未儲存；連線恢復後請確認結果再重試。</Notice></div>}{allowed && <details className="workspace-context"><summary>搜尋授權專案／快速操作</summary><form className="form-grid" onSubmit={e => { e.preventDefault(); setPage(1); setQuery(String(new FormData(e.currentTarget).get("q") || "")); }}><label>搜尋目前企業授權專案<input name="q" maxLength={120} type="search" placeholder="專案或公司名稱" /></label><button className="button" type="submit">搜尋</button></form>{query !== null && (result.loading ? <Loading /> : result.error ? <ErrorState error={result.error} retry={result.reload} /> : <><p role="status">共 {result.data?.total ?? "未取得"} 個授權專案</p><ul>{items(result.data).map(row => <li key={row.id}><Link href={`${internal ? "/admin" : ""}/projects/${row.id}`}>{row.company_name} · {row.name}</Link></li>)}</ul><div className="actions"><button type="button" disabled={page === 1} onClick={() => setPage(p => p - 1)}>上一頁</button><span>第 {page} 頁</span><button type="button" disabled={page * 5 >= (result.data?.total || 0)} onClick={() => setPage(p => p + 1)}>下一頁</button></div></>)}{internal && session?.roles.includes("pm") && <div className="actions"><Link href="/admin/projects">建立專案</Link><Link href="/admin/quotes">建立報價</Link></div>}</details>}</>;
}
