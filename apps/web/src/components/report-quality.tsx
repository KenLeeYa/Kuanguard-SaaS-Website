"use client";
import { useEffect, useRef, useState } from "react";
import { ApiError, dateTime, useMutation, useResource, useSession, type Row } from "@/lib/api";
import { reportChecks, reportQuality, reportStage } from "@/lib/report-quality";
import { ErrorState, MutationStatus, Notice, Status } from "./ui";

export function QualitySummary({ job }: { job: Row }) {
  const qa = reportQuality(job);
  const labels: Record<string, string> = { generated_and_reopened: "產物已生成並重新開啟", requires_per_page_review: "待人工逐頁檢視", not_performed_by_generator: "產製器未執行 Office 視覺驗證" };
  const value = (key: string) => typeof qa?.[key] === "string" ? labels[String(qa[key])] || "待確認（產製器回報其他狀態）" : "未取得證據";
  return <><div className="quality-grid"><div><strong>檔案結構</strong><p>{value("structural")}</p></div><div><strong>視覺版面</strong><p>{value("visual")}</p></div><div><strong>Office 渲染</strong><p>{value("office_render")}</p></div><div><strong>模板版本</strong><p>{job.manifest?.template_version || "未取得"}</p></div><div><strong>正式啟用證據</strong><p>{qa?.production_ready === true ? "已具備（仍需人工發布確認）" : "未具備，不能宣稱正式可用"}</p></div></div><div className="table-scroll" tabIndex={0} aria-label="報告品質證據"><table><caption>核定快照與產物檢核</caption><thead><tr><th scope="col">檢核</th><th scope="col">結果</th><th scope="col">口徑及限制</th></tr></thead><tbody>{reportChecks(job).map(check => <tr key={check.label}><th scope="row">{check.label}</th><td>{check.state === "confirmed" ? "已比對／取得" : check.state === "mismatch" ? "不一致，請停止發布並核對" : "未確認"}</td><td>{check.detail}</td></tr>)}</tbody></table></div>{!qa && <Notice tone="warning">此工作沒有品質證據；不得當作檢核通過。</Notice>}</>;
}

export function JobMonitor({ id, onUpdate }: { id: string; onUpdate: (row: Row) => void }) {
  const { session } = useSession();
  const resource = useResource(session ? `/internal/report-jobs/${encodeURIComponent(id)}` : null);
  const action = useMutation();
  const [checks, setChecks] = useState(0);
  const [updated, setUpdated] = useState("");
  const [online, setOnline] = useState(true);
  const [wake, setWake] = useState(0);
  const previousStatus = useRef<string | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const scope = `${session?.tenant.id}:${session?.user.id}:${session?.partner_id}:${session?.delegated}`;
  useEffect(() => { setChecks(0); setUpdated(""); setAnnouncement(""); previousStatus.current = null; }, [id, scope]);
  useEffect(() => {
    const resume = () => { setOnline(navigator.onLine); setWake(n => n + 1); };
    resume();
    window.addEventListener("online", resume); window.addEventListener("offline", resume);
    document.addEventListener("visibilitychange", resume);
    return () => { window.removeEventListener("online", resume); window.removeEventListener("offline", resume); document.removeEventListener("visibilitychange", resume); };
  }, []);
  useEffect(() => {
    if (!resource.data) return;
    onUpdate(resource.data); setUpdated(new Date().toISOString());
    const status = String(resource.data.status);
    if (previousStatus.current && previousStatus.current !== status) setAnnouncement(`報告工作狀態已更新：${reportStage(resource.data)}`);
    previousStatus.current = status;
  }, [resource.data]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (resource.error || !session) onUpdate({ id, status: "unavailable" }); }, [resource.error, session]); // eslint-disable-line react-hooks/exhaustive-deps
  const denied = resource.error instanceof ApiError && [401, 403, 404].includes(resource.error.status);
  const active = ["queued", "pending", "processing", "running"].includes(resource.data?.status) || ["queued", "processing", "running"].includes(resource.data?.queue_status);
  useEffect(() => {
    if (!session || denied || resource.loading || checks >= 60 || !online || document.visibilityState !== "visible") return;
    if (!active && !resource.error) return;
    const timer = window.setTimeout(() => { setChecks(n => n + 1); resource.reload(); }, 5000);
    return () => clearTimeout(timer);
  }, [active, denied, online, resource.loading, resource.error, checks, wake, id, scope]); // eslint-disable-line react-hooks/exhaustive-deps
  const retryable = !!resource.data?.queue_job_id && ["failed", "dead_letter"].includes(resource.data?.queue_status) && session?.roles.includes("reviewer");
  return <div className="section-stack"><div role="status" aria-live="polite"><strong>{resource.data ? reportStage(resource.data) : "等待取得報告工作狀態"}</strong><p>伺服器工作狀態：<Status domain="report" value={resource.data?.status} /> · 最近取得：{updated ? dateTime(updated) : "尚未取得"}</p>{announcement && <p>{announcement}</p>}</div>{!online && <Notice tone="warning">目前離線，工作仍可能在伺服器執行。連線恢復後會接續查詢，請勿重複建立。</Notice>}{checks >= 60 && <Notice>本次自動確認已達上限；可手動重新確認並繼續觀察相同工作。</Notice>}<p className="form-help">每 5 秒確認，最多 60 次；背景分頁及離線時暫停，回到頁面或連線後恢復。切頁、登出、撤權及完成後停止。顯示實際階段，不推估完成百分比。</p>{resource.error && <ErrorState error={resource.error} retry={denied ? undefined : resource.reload} />}<div className="actions"><button type="button" className="button button-secondary" disabled={resource.loading || !online || denied || !session} onClick={() => { setChecks(0); resource.reload(); }}>重新確認工作狀態</button>{retryable && <button type="button" className="button" disabled={action.pending || !online} onClick={async () => { if (await action.mutate(`/internal/jobs/${encodeURIComponent(resource.data!.queue_job_id)}/retry`)) { setChecks(0); resource.reload(); } }}>重試原工作（沿用核定快照）</button>}</div><MutationStatus action={action} success="原工作已重新排隊；沒有新增快照或重複建立報告。" /></div>;
}
