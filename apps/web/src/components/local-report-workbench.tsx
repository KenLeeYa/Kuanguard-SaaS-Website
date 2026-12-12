"use client";

import { useState, type FormEvent } from "react";
import { ApiError, items, useMutation, useResource, useSession } from "@/lib/api";
import { Card, DataTable, ErrorState, Metric, MutationStatus, Notice, Status } from "./ui";
import { ReportTemplateManager } from "./report-template-manager";

const qualityLabels: Record<string, string> = { assumedTaipeiTimestampRows: "依台北時區解讀", invalidEmailRows: "Email 格式無效", invalidTimestampRows: "時間無效", unknownActionRows: "未知動作", attachmentOpenWithoutNameRows: "附件事件缺少檔名", exactDuplicateRows: "完全重複列", automatedEventCount: "疑似自動事件" };

export function LocalReportWorkbench() {
  const { session } = useSession();
  const enabled = !!session?.development && !session.delegated && session.roles.some(r => ["engineer", "reviewer", "pm"].includes(r));
  const projects = useResource(enabled ? "/internal/projects?page_size=100" : null);
  const [project, setProject] = useState("");
  const [name, setName] = useState("");
  const [service, setService] = useState("VA");
  const [socialSource, setSocialSource] = useState("file");
  const [reportId, setReportId] = useState("");
  const [scope, setScope] = useState("");
  const [targetCount, setTargetCount] = useState("");
  const [reportTitle, setReportTitle] = useState("");
  const [reportDate, setReportDate] = useState("");
  const [file, setFile] = useState<{ name: string; base64: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [downloaded, setDownloaded] = useState(false);
  const preview = useMutation();
  const sourceRows = preview.result?.metadata?.raw_severity_counts ?? {};
  const linked = service === "SE" && socialSource === "bridge";
  const linkedReports = useResource(enabled && linked && project ? `/internal/social-link/reports?project_id=${encodeURIComponent(project)}` : null);
  if (!enabled) return null;
  const social = service === "SE";
  const endpoint = linked ? "/internal/social-link" : social ? "/internal/social-reports" : "/internal/assessment-drafts";
  const payload = linked ? { project_id: project, report_id: reportId } : { project_id: project, filename: file?.name, content_base64: file?.base64,
    ...(social ? { campaign_name: name, target_count: targetCount ? Number(targetCount) : null }
      : { service_code: service, planned_assets: scope.split(/\r?\n/).map(s => s.trim()).filter(Boolean), report_title: reportTitle, report_date: reportDate || null }) };
  const clear = () => { preview.clear(); setError(null); setDownloaded(false); };

  async function readFile(selected?: File) {
    clear(); setFile(null);
    if (!selected) return;
    setBusy(true);
    try {
      const extensions = social ? /\.(xlsx|json)$/i : service === "VA" ? /\.(csv|nessus)$/i : /\.(csv|xml)$/i;
      if (!extensions.test(selected.name) || selected.size > (social ? 4 : 64) * 1024 * 1024 || selected.size === 0) throw new Error(`請選擇符合服務格式且 ${social ? 4 : 64} MiB 以內的結果檔。`);
      const base64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = () => reject(new Error("無法讀取檔案，請重新選擇。"));
        reader.readAsDataURL(selected);
      });
      setFile({ name: selected.name, base64 });
    } catch (e) { setError(e as Error); }
    finally { setBusy(false); }
  }

  async function analyze(event: FormEvent) {
    event.preventDefault(); setError(null); setDownloaded(false);
    await preview.mutate(`${endpoint}/preview`, payload);
  }

  async function download() {
    if (!preview.result || busy) return;
    setBusy(true); setError(null); setDownloaded(false);
    try {
      const response = await fetch(`/api${endpoint}/download`, {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": session?.csrf_token || "" },
        body: JSON.stringify({ ...payload, ...(!social ? { template_version_id: preview.result.metadata?.report_options?.template?.id || null } : {}), analysis_hash: preview.result.analysisHash }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new ApiError(response.status, data.detail?.code || "REPORT_FAILED", data.detail?.message || "無法產製報告，請稍後重試。");
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url; link.download = social ? "kuanguard-social-draft.zip" : "kuanguard-assessment-draft.zip";
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setDownloaded(true);
    } catch (e) { setError(e as Error); }
    finally { setBusy(false); }
  }

  return <Card title="本機報表工具 · VA／WVA／社交工程">
    <p>選擇授權專案並上傳既有結果，自動解析統計及產製 Word、Excel、來源明細與雜湊清冊。</p>
    <Notice>此入口產製未覆核草稿。來源與報告不存入伺服器檔案庫；下載明細可能含資產或人員資料，請依案件授權保管。</Notice>
    {projects.error && <ErrorState error={projects.error} retry={projects.reload} />}
    {!social && project && <ReportTemplateManager key={`${project}-${service}`} project={project} service={service} changed={clear} />}
    <form className="form-stack section-gap" onSubmit={analyze}>
      <fieldset disabled={busy || preview.pending} style={{ border: 0, padding: 0, minWidth: 0 }}>
        <div className="form-grid">
          <label>分析服務<select value={service} onChange={e => { setService(e.target.value); setFile(null); clear(); }}><option value="VA">VA 弱點掃描</option><option value="WVA">WVA 網站弱點</option><option value="SE">社交工程結果</option></select></label>
          <label>授權專案<select required value={project} onChange={e => { setProject(e.target.value); setReportId(""); clear(); }}><option value="">選擇專案</option>{items(projects.data).map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          {social && <label>社交報告來源<select value={socialSource} onChange={e => { setSocialSource(e.target.value); setFile(null); setReportId(""); clear(); }}><option value="file">檔案匯入</option><option value="bridge">SEA 已授權報告</option></select></label>}
          {linked && <label>SEA 報告版本<select required value={reportId} disabled={linkedReports.loading || !!linkedReports.error} onChange={e => { setReportId(e.target.value); clear(); }}><option value="">選擇已授權報告</option>{items(linkedReports.data).map(r => <option key={r.id} value={r.id}>{r.name} · {r.id.slice(0, 8)}</option>)}</select></label>}
          {social && !linked && <><label>活動名稱<input required maxLength={120} value={name} onChange={e => { setName(e.target.value); clear(); }} /></label>
          <label>活動完整總人數（選填）<input type="number" min={1} max={1000000} step={1} value={targetCount} onChange={e => { setTargetCount(e.target.value); clear(); }} /></label></>}
          {!linked && <label>來源結果檔<input key={`${service}-${socialSource}`} type="file" accept={social ? ".xlsx,.json" : service === "VA" ? ".csv,.nessus" : ".csv,.xml"} required onChange={e => void readFile(e.target.files?.[0])} /></label>}
          {!social && <><label>報告抬頭（選填，預設專案名稱）<input maxLength={120} value={reportTitle} onChange={e => { setReportTitle(e.target.value); clear(); }} /></label>
          <label>文件日期（選填）<input type="date" value={reportDate} onChange={e => { setReportDate(e.target.value); clear(); }} /></label></>}
        </div>
        {!social && <label>預定檢測資產（每行一個 IP／網站，選填）<textarea rows={3} maxLength={500000} value={scope} onChange={e => { setScope(e.target.value); clear(); }} /></label>}
        {linked && <><p className="form-help">唯讀取得此專案已授權的 SEA JSON 報告版本。活動名稱與申報總人數取自來源；下載時再次驗證來源雜湊。</p>
          {linkedReports.loading && <p role="status">正在連接 SEA…</p>}
          {linkedReports.error && <ErrorState error={linkedReports.error} retry={() => { clear(); setReportId(""); linkedReports.reload(); }} />}
          {linkedReports.data && <Notice>SEA 已連線：{linkedReports.data.cell_id}。{items(linkedReports.data).length ? `可讀取 ${items(linkedReports.data).length} 份報告。` : "目前沒有已授權的 JSON 報告。"}</Notice>}
        </>}
        <p className="form-help">{social ? "每次最多 5000 筆、4 MiB。" : "每次最多 30000 筆、64 MiB。"}{social ? "支援 rawdata XLSX 與 SEA 2.0 JSON；未填總人數時不計算比例，已填數值僅作申報分母。" : "VA：Nessus CSV／.nessus；WVA：AppScan XML／all.csv。未提供完成證據的資產保留未檢測或證據不足。"}</p>
        {!social && <p className="form-help">未指定公司／專案範本時使用既有六章草稿；已指定時依所選 Word 的欄位及表格產製。完整紀錄保留於 Excel／CSV。各檔案分開解析，請勿將經篩選的 all.csv 視為完整 XML 的相同結果。</p>}
        <button className="button" disabled={!project || !!projects.error || (linked ? !reportId || linkedReports.loading || !!linkedReports.error : !file || (social && !name))}>解析並預覽統計</button>
      </fieldset>
      <MutationStatus action={{ ...preview, result: null }} />
    </form>
    {error && <ErrorState error={error} />}
    {preview.result && <div className="section-stack section-gap">
      {social ? <><div className="metrics"><Metric label="來源事件" value={preview.result.metrics.eventCount} detail="含重複與待確認事件" /><Metric label="觀測人數" value={preview.result.metrics.observedRecipients} detail="依有效 Email 去重" /><Metric label="點閱人數（待覆核）" value={preview.result.metrics.uniqueClicked} detail="排除已辨識的自動事件" /><Metric label="疑似自動事件" value={preview.result.metrics.automatedEventCount} detail="仍需核對來源分類" /></div>
      <DataTable rows={Object.entries(preview.result.quality).map(([label, count]) => ({ label: qualityLabels[label] || label, count }))} columns={[{ key: "label", title: "資料品質指標" }, { key: "count", title: "列數" }]} /></>
      : <><div className="metrics"><Metric label="四級弱點種類" value={preview.result.statistics.definition_count} detail="依來源方法與弱點 ID" /><Metric label="四級弱點實例" value={preview.result.statistics.occurrence_count} detail="資訊與未知另外列示" /><Metric label="資訊級" value={preview.result.statistics.informational_count} detail="保留原始紀錄" /><Metric label="未知風險" value={preview.result.statistics.unknown_count} detail="待來源確認" /></div>
      <p className="form-help">原始來源 {preview.result.metadata.raw_rows} 列；同實例重複 {preview.result.metadata.duplicate_rows} 列。差異證據保留於 ZIP 的 source-variants.json。</p>
      <DataTable rows={Object.entries(preview.result.statistics.source_severity_counts).map(([level, count]) => ({ level, count, raw: sourceRows[level] }))} columns={[{ key: "level", title: "來源風險" }, { key: "raw", title: "來源列數" }, { key: "count", title: "去重實例" }]} />
      <DataTable rows={preview.result.statistics.assets} columns={[{ key: "asset", title: "資產" }, { key: "status", title: "來源覆蓋狀態", render: row => <Status value={row.status} /> }, { key: "risk_count", title: "四級弱點數" }]} /></>}
      {preview.result.warnings.map((warning: string) => <p className="form-help" key={warning}>{warning}</p>)}
      {preview.result.sourceIntegration && <p className="form-help" style={{ overflowWrap: "anywhere" }}>SEA 來源：{preview.result.sourceIntegration.cellId} · 報告 {preview.result.sourceIntegration.reportId} · 活動 {preview.result.campaignName}</p>}
      <p className="mono" style={{ overflowWrap: "anywhere" }}>分析 SHA-256：{preview.result.analysisHash}</p>
      {!social && preview.result.metadata?.report_options?.template && <Notice>套用範本：{preview.result.metadata.report_options.template.name} · v{preview.result.metadata.report_options.template.version}；出具單位：{preview.result.metadata.report_options.template.publisher}。此預覽已固定範本版本。</Notice>}
      <button className="button" disabled={busy || preview.pending} onClick={() => void download()}>{busy ? "產製中…" : `下載 Word／Excel／${social ? "JSON" : "CSV"} 草稿 ZIP`}</button>
      {downloaded && <Notice>報告已產製並交由瀏覽器下載，請核對內容；尚未發布為客戶正式報告。</Notice>}
    </div>}
  </Card>;
}
