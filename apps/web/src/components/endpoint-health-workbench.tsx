"use client";

import { useEffect, useRef, useState } from "react";
import { dateTime, items, request, useMutation, useSession, type Row } from "@/lib/api";
import { BatchPicker } from "./workspace-tools";
import { EndpointUploadGrants } from "./endpoint-upload-grants";
import { Card, DataTable, ErrorState, Metric, MutationStatus, Notice, PageHeading, Status } from "./ui";

const MAX_BYTES = 16 * 1024 * 1024;
const hex = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer), n => n.toString(16).padStart(2, "0")).join("");
function base64(buffer: ArrayBuffer) {
  const bytes = new Uint8Array(buffer); let binary = "";
  for (let start = 0; start < bytes.length; start += 8192) binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
  return btoa(binary);
}

export function EndpointHealthWorkbench() {
  const { session } = useSession();
  const [batch, setBatch] = useState<Row | null>(null);
  if (!session?.development || session.delegated) return <Notice>EndpointHealth 分析目前僅提供本機開發環境的直接授權工作階段。</Notice>;
  return <><PageHeading title="EndpointHealth 交換檔分析" description="選擇已指派的系統健診批次，匯入交換檔，由背景工作 自動分析。" />
    <Notice>自動初判・待人工覆核。未評估不代表通過，證據完整性不代表來源主機身分已獲簽章驗證。</Notice>
    <Card title="授權批次"><BatchPicker selected={batch?.id || ""} onSelect={setBatch} servicesOnly /></Card>
    {batch && (batch.service_code === "SHC" ? <EndpointHealthBatch key={`${session.tenant.id}:${session.user.id}:${session.csrf_token}:${batch.id}`} batch={batch} /> : <Notice tone="warning">請選擇 SHC 系統健診批次。</Notice>)}</>;
}

export function EndpointHealthBatch({ batch, deviceClass }: { batch: Row; deviceClass?: string }) {
  const { session } = useSession();
  const action = useMutation();
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<Error | null>(null);
  const [loadError, setLoadError] = useState<Error | null>(null);
  const [reading, setReading] = useState(false);
  const [records, setRecords] = useState<Row[]>([]);
  const [selected, setSelected] = useState("");
  const [result, setResult] = useState<Row | null>(null);
  const [revision, setRevision] = useState(0);
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  useEffect(() => {
    const controller = new AbortController(); let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const list = await request(`/internal/endpoint-health/imports?batch_id=${encodeURIComponent(batch.id)}${deviceClass ? `&device_class=${deviceClass}` : ""}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        const filtered = items(list).filter(row => !deviceClass || row.device_class === deviceClass);
        setRecords(filtered);
        const id = selected || filtered[0]?.id;
        if (id) {
          const detail = await request(`/internal/endpoint-health/imports/${encodeURIComponent(id)}`, { signal: controller.signal });
          if (!controller.signal.aborted) setResult(detail);
        } else setResult(null);
        setLoadError(null);
        if (!controller.signal.aborted) timer = setTimeout(poll, 2000);
      } catch (caught) { if (!controller.signal.aborted) { setLoadError(caught as Error); setResult(null); } }
    }
    setResult(null); void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [batch.id, selected, revision, deviceClass]);

  async function submit() {
    const current = ++generation.current; setReading(true); setError(null);
    try {
      if (files.length !== 2) throw new Error("請選擇同次匯出的 endpoint-platform.json 與 exchange-manifest.json，共 2 個檔案。");
      const documentFile = files.find(f => f.name === "endpoint-platform.json");
      const manifestFile = files.find(f => f.name === "exchange-manifest.json");
      if (!documentFile || !manifestFile || documentFile.size > MAX_BYTES || manifestFile.size > 4096) throw new Error("檔名或大小不符：交換 JSON 上限 16 MiB，清單上限 4 KiB。");
      const bytes = await documentFile.arrayBuffer();
      const manifestBytes = await manifestFile.arrayBuffer();
      const manifest = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(manifestBytes));
      if (manifest.sha256 !== hex(await crypto.subtle.digest("SHA-256", bytes))) throw new Error("交換檔與清單雜湊不符，請清除後重新選擇。");
      if (current !== generation.current) return;
      const value = await action.mutate("/internal/endpoint-health/imports", { batch_id: batch.id, document_base64: base64(bytes), manifest_base64: base64(manifestBytes) });
      if (value && current === generation.current) { setFiles([]); setSelected(value.id); setRevision(v => v + 1); }
    } catch (caught) { if (current === generation.current) setError(caught as Error); }
    finally { if (current === generation.current) setReading(false); }
  }
  const canUpload = session?.roles.includes("engineer") && batch.engineer_id === session.user.id;
  return <div className="section-stack">
    {canUpload && !deviceClass && <EndpointUploadGrants batchId={batch.id} />}
    {canUpload && !deviceClass && <Card title="匯入交換檔"><p>選擇同次匯出的 endpoint-platform.json 與 exchange-manifest.json。assetId 必須精確對應本批次授權範圍中的平台資產 ID。每次匯入一台資產，JSON 上限 16 MiB。</p>
      <label>加入 EndpointHealth 檔案<input type="file" multiple accept=".json" disabled={reading || action.pending} onChange={event => {
        const added = Array.from(event.target.files || []);
        generation.current += 1; setError(null); setFiles(previous => [...previous, ...added]); event.target.value = "";
      }} /></label><p aria-live="polite">已選擇 {files.length} 個檔案 · {(files.reduce((sum, f) => sum + f.size, 0) / 1024).toFixed(1)} KiB / 16384 KiB</p>
      <div className="actions"><button className="button" disabled={!files.length || reading || action.pending} onClick={() => void submit()}>{reading || action.pending ? "正在送出…" : "送出背景分析"}</button>
        <button className="button button-secondary" disabled={reading || action.pending} onClick={() => { generation.current += 1; setFiles([]); setError(null); }}>清除檔案</button></div>
      <MutationStatus action={action} success="證據已入庫；分析結果將由背景工作完成後顯示。" /></Card>}
    {error && <div role="alert"><Notice tone="danger">{error.message}</Notice></div>}
    {loadError && <ErrorState error={loadError} retry={() => { setLoadError(null); setRevision(v => v + 1); }} />}
    <Card title="分析紀錄"><label>選擇分析<select value={selected || records[0]?.id || ""} onChange={event => { setResult(null); setSelected(event.target.value); }}><option value="">尚無分析紀錄</option>{records.map(row => <option key={row.id} value={row.id}>{dateTime(row.created_at)} · {row.id.slice(0, 8)}</option>)}</select></label>
      {result && <><p role="status">背景工作：<Status value={result.status === "running" ? "processing" : result.status} /> · 待人工覆核</p>
        {["queued", "running"].includes(result.status) && <Notice>已保存證據，正在等候或執行本機 Worker。若持續等待，請確認背景服務已啟動。</Notice>}
        {["failed", "dead_letter", "cancelled"].includes(result.status) && <Notice tone="danger">分析未完成（{result.error_code || result.status}）。請核對來源版本、批次授權與交換檔；此紀錄不代表沒有風險。</Notice>}
        {canUpload && result.status === "failed" && result.attempts < 3 && <button className="button button-secondary" disabled={action.pending} onClick={async () => {
          if (await action.mutate(`/internal/endpoint-health/imports/${result.id}/retry`, {})) setRevision(value => value + 1);
        }}>修正原因後重試分析</button>}
        {result.analysis && <AnalysisResult result={result} />}</>}
    </Card>
  </div>;
}

const verdictLabel: Record<string, string> = { pass: "通過", fail: "失敗", unknown: "未知", not_applicable: "不適用" };
function AnalysisResult({ result }: { result: Row }) {
  const analysis = result.analysis;
  return <div className="section-stack" data-testid="endpoint-health-result">
    <Notice tone="warning">背景分析已完成自動初判，尚未人工核定、尚未發布。雜湊一致不能認證來源端點；未知與不適用不計為通過。</Notice>
    <div className="metrics-grid">{Object.entries(verdictLabel).map(([key, label]) => <Metric key={key} label={label} value={analysis.verdicts[key]} detail="自動初判" />)}</div>
    <p>資產：{analysis.assetId} · 分類：{result.device_class} · 工具 {analysis.source.toolVersion} · 規則 {analysis.source.ruleVersion}</p>
    <p>證據完整 {analysis.coverage.complete} / {analysis.coverage.total} · 不完整 {analysis.coverage.incomplete} · 取消：{analysis.coverage.cancelled ? "是" : "否"}</p>
    <h3>發現與改善建議</h3><DataTable rows={analysis.findings} title="EndpointHealth 發現" columns={[
      { key: "id", title: "規則" }, { key: "title", title: "問題" }, { key: "severity", title: "來源風險" },
      { key: "verdict", title: "平台初判", render: r => verdictLabel[r.verdict] },
      { key: "sourceVerdict", title: "工具判定", render: r => verdictLabel[r.sourceVerdict] },
      { key: "detail", title: "證據說明" }, { key: "recommendation", title: "改善建議" }]} />
    <h3>證據覆蓋</h3><DataTable rows={analysis.facts} title="EndpointHealth 證據" columns={[
      { key: "id", title: "證據 ID" }, { key: "module", title: "模組" }, { key: "status", title: "收集狀態" },
      { key: "observedAt", title: "觀測時間", render: r => dateTime(r.observedAt) }]} />
    <details><summary>來源追溯與限制</summary><p>來源執行：{analysis.source.runId}</p><p>身分假名範圍：{analysis.identityScopeId || "未提供；不可跨範圍推論為同一主機"}</p>
      <p>解析版本：{result.parser_version}</p><p>交換檔 SHA-256：<code style={{ overflowWrap: "anywhere" }}>{result.document_hash}</code></p>
      <p>來源 manifest SHA-256：<code style={{ overflowWrap: "anywhere" }}>{analysis.source.manifestSha256}</code></p>
      <ul>{analysis.limitations.map((text: string) => <li key={text}>{text}</li>)}</ul></details>
  </div>;
}
