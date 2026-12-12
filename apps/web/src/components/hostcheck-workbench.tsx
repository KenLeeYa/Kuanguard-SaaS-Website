"use client";

import { useEffect, useRef, useState } from "react";
import { dateTime, items, request, useMutation, useSession, type Row } from "@/lib/api";
import { BatchPicker } from "./workspace-tools";
import { Card, DataTable, ErrorState, Metric, MutationStatus, Notice, PageHeading, Status } from "./ui";

const MAX_BYTES = 4 * 1024 * 1024;
const hex = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer), n => n.toString(16).padStart(2, "0")).join("");
function base64(buffer: ArrayBuffer) {
  const bytes = new Uint8Array(buffer); let binary = "";
  for (let start = 0; start < bytes.length; start += 8192) binary += String.fromCharCode(...bytes.subarray(start, start + 8192));
  return btoa(binary);
}

export function HostCheckWorkbench() {
  const { session } = useSession();
  const [batch, setBatch] = useState<Row | null>(null);
  if (!session?.development || session.delegated) return <Notice>HostCheck 分析目前僅提供本機開發環境的直接授權工作階段。</Notice>;
  return <><PageHeading title="HostCheck 加密證據分析" description="選擇已指派的系統健診批次，匯入加密證據，由背景 Analyzer 自動分析。" />
    <Notice>自動初判・待人工覆核。未評估不代表通過，證據完整性不代表來源主機身分已獲簽章驗證。</Notice>
    <Card title="授權批次"><BatchPicker selected={batch?.id || ""} onSelect={setBatch} servicesOnly /></Card>
    {batch && (batch.service_code === "SHC" ? <HostCheckBatch key={`${session.tenant.id}:${session.user.id}:${session.csrf_token}:${batch.id}`} batch={batch} /> : <Notice tone="warning">請選擇 SHC 系統健診批次。</Notice>)}</>;
}

function HostCheckBatch({ batch }: { batch: Row }) {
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
        const list = await request(`/internal/hostcheck/imports?batch_id=${encodeURIComponent(batch.id)}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRecords(items(list));
        const id = selected || items(list)[0]?.id;
        if (id) {
          const detail = await request(`/internal/hostcheck/imports/${encodeURIComponent(id)}`, { signal: controller.signal });
          if (!controller.signal.aborted) setResult(detail);
        } else setResult(null);
        setLoadError(null);
        if (!controller.signal.aborted) timer = setTimeout(poll, 2000);
      } catch (caught) { if (!controller.signal.aborted) { setLoadError(caught as Error); setResult(null); } }
    }
    setResult(null); void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [batch.id, selected, revision]);

  async function submit() {
    const current = ++generation.current; setReading(true); setError(null);
    try {
      if (!files.length || files.length > 16 || files.reduce((sum, f) => sum + f.size, 0) > MAX_BYTES) throw new Error("請選擇 1–8 組證據與收據，合計不超過 4 MiB。");
      const inputs = await Promise.all(files.map(async file => {
        const bytes = await file.arrayBuffer();
        return { bytes, document: JSON.parse(new TextDecoder().decode(bytes)), sha256: hex(await crypto.subtle.digest("SHA-256", bytes)) };
      }));
      const evidence = inputs.filter(i => i.document.format === "hostcheck-encrypted/v1");
      const receipts = inputs.filter(i => i.document.format === "hostcheck-receipt/v1");
      if (!evidence.length || evidence.length !== receipts.length || inputs.length !== evidence.length * 2) throw new Error("只接受 evidence.hcs.json 與對應 receipt.json；不接受明文報告。");
      const runs = evidence.map(item => {
        const matches = receipts.filter(r => r.document.artifacts?.length === 1 && r.document.artifacts[0].sha256 === item.sha256);
        if (matches.length !== 1) throw new Error("證據與收據雜湊不符或重複，請清除後重新選擇。");
        return { evidence_base64: base64(item.bytes), receipt_base64: base64(matches[0].bytes) };
      });
      if (current !== generation.current) return;
      const value = await action.mutate("/internal/hostcheck/imports", { batch_id: batch.id, runs });
      if (value && current === generation.current) { setFiles([]); setSelected(value.id); setRevision(v => v + 1); }
    } catch (caught) { if (current === generation.current) setError(caught as Error); }
    finally { if (current === generation.current) setReading(false); }
  }
  const canUpload = session?.roles.includes("engineer") && batch.engineer_id === session.user.id;
  return <div className="section-stack">
    {canUpload && <Card title="匯入加密證據"><p>每台主機選擇同一執行目錄的 evidence.hcs.json 與 receipt.json，可分次加入其他主機。私鑰由本機分析服務保管。</p>
      <label>加入 HostCheck 檔案<input type="file" multiple accept=".json" disabled={reading || action.pending} onChange={event => {
        const added = Array.from(event.target.files || []);
        generation.current += 1; setError(null); setFiles(previous => [...previous, ...added]); event.target.value = "";
      }} /></label><p aria-live="polite">已選擇 {files.length} 個檔案 · {(files.reduce((sum, f) => sum + f.size, 0) / 1024).toFixed(1)} KiB / 4096 KiB</p>
      <div className="actions"><button className="button" disabled={!files.length || reading || action.pending} onClick={() => void submit()}>{reading || action.pending ? "正在送出…" : "送出背景分析"}</button>
        <button className="button button-secondary" disabled={reading || action.pending} onClick={() => { generation.current += 1; setFiles([]); setError(null); }}>清除檔案</button></div>
      <MutationStatus action={action} success="證據已入庫；分析結果將由背景工作完成後顯示。" /></Card>}
    {error && <div role="alert"><Notice tone="danger">{error.message}</Notice></div>}
    {loadError && <ErrorState error={loadError} retry={() => { setLoadError(null); setRevision(v => v + 1); }} />}
    <Card title="分析紀錄"><label>選擇分析<select value={selected || records[0]?.id || ""} onChange={event => { setResult(null); setSelected(event.target.value); }}><option value="">尚無分析紀錄</option>{records.map(row => <option key={row.id} value={row.id}>{dateTime(row.created_at)} · {row.id.slice(0, 8)}</option>)}</select></label>
      {result && <><p role="status">背景工作：<Status value={result.status === "running" ? "processing" : result.status} /> · 待人工覆核</p>
        {["queued", "running"].includes(result.status) && <Notice>已保存證據，正在等候或執行本機 Worker。若持續等待，請確認背景服務已啟動。</Notice>}
        {["failed", "dead_letter", "cancelled"].includes(result.status) && <Notice tone="danger">分析未完成（{result.error_code || result.status}）。請核對來源版本、金鑰、批次授權與證據；此紀錄不代表沒有風險。</Notice>}
        {canUpload && result.status === "failed" && result.attempts < 3 && <button className="button button-secondary" disabled={action.pending} onClick={async () => {
          if (await action.mutate(`/internal/hostcheck/imports/${result.id}/retry`, {})) setRevision(value => value + 1);
        }}>修正原因後重試分析</button>}
        {result.analysis && <AnalysisResult result={result} />}</>}
    </Card>
  </div>;
}

function AnalysisResult({ result }: { result: Row }) {
  const analysis = result.analysis; const summary = analysis.summary;
  return <div className="section-stack" data-testid="hostcheck-result"><Notice tone="warning">Analyzer 已完成自動初判，尚未人工核定、尚未發布。部分收集失敗與未評估項目保留在下方。</Notice>
    <div className="metrics-grid"><Metric label="資產" value={summary.assetCount} detail={`完整 ${summary.completedRuns} · 部分完成 ${summary.partialRuns}`} />
      <Metric label="風險發現" value={summary.findingCount} detail={`高 ${summary.findingsBySeverity.high} · 中 ${summary.findingsBySeverity.medium} · 低 ${summary.findingsBySeverity.low}`} />
      <Metric label="規則已評估" value={summary.coverage.evaluatedPercent ?? "未知"} suffix="%" detail={`通過 ${summary.coverage.passed} · 發現 ${summary.coverage.findings} · 未評估 ${summary.coverage.notEvaluated}`} />
      <Metric label="證據品質問題" value={summary.dataQualityIssueCount} detail={`收集器失敗 ${summary.collectorsFailed}；未評估不等於通過`} /></div>
    <h3>資產與觀測時間</h3><DataTable rows={analysis.assets} title="HostCheck 資產" columns={[{ key: "assetId", title: "資產" }, { key: "generatedAt", title: "觀測時間", render: r => dateTime(r.generatedAt) }, { key: "status", title: "收集狀態", render: r => r.status === "partial" ? "部分完成" : "收集完成" }, { key: "collectorsFailed", title: "失敗收集器" }, { key: "productVersion", title: "工具版本" }]} />
    <h3>風險發現與建議</h3><DataTable rows={analysis.findings} title="HostCheck 發現" columns={[{ key: "assetId", title: "資產" }, { key: "severityLabel", title: "風險" }, { key: "ruleId", title: "規則" }, { key: "title", title: "問題" }, { key: "recommendation", title: "改善建議" }]} />
    <h3>規則覆蓋</h3><DataTable rows={analysis.coverage} title="HostCheck 覆蓋" columns={[{ key: "assetId", title: "資產" }, { key: "ruleId", title: "規則" }, { key: "disposition", title: "自動判定", render: r => ({ passed: "規則通過", finding: "風險發現", "not-evaluated": "未評估" })[r.disposition as string] || "未知" }, { key: "rulePackVersion", title: "規則包版本" }]} />
    <h3>資料品質與限制</h3><DataTable rows={analysis.dataQuality} title="HostCheck 資料品質" columns={[{ key: "code", title: "代碼" }, { key: "message", title: "問題" }, { key: "recommendation", title: "處理建議" }]} />
    <details><summary>證據追溯與限制事項</summary><p>證據 SHA-256：<code style={{ overflowWrap: "anywhere" }}>{result.source_hash}</code></p><p>Analyzer 版本綁定：<code style={{ overflowWrap: "anywhere" }}>{result.runtime_hash}</code></p>
      <DataTable rows={result.runs} title="HostCheck 證據驗證" columns={[{ key: "runId", title: "來源執行" }, { key: "assetId", title: "資產" }, { key: "integrity", title: "完整性", render: r => `收據 ${r.integrity.outerReceipt} / 內部清單 ${r.integrity.innerManifest} / 稽核鏈 ${r.integrity.auditChain}` }]} />
      <ul>{analysis.limitations.map((text: string) => <li key={text}>{text}</li>)}</ul></details>
  </div>;
}
