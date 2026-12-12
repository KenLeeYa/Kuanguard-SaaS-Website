"use client";

import { useState } from "react";
import { dateTime, items, useMutation, useResource, useSession, type Row } from "@/lib/api";
import { EndpointHealthBatch } from "./endpoint-health-workbench";
import { Card, ErrorState, MutationStatus, Notice } from "./ui";

export function EndpointProject({ batches }: { batches: Row[] }) {
  const { session } = useSession();
  const [selected, setSelected] = useState("");
  const choices = batches.filter(batch => batch.service_code === "SHC");
  const batch = choices.find(row => row.id === selected) || choices[0];
  if (!session?.development || session.delegated) return <Notice>目前為本機驗證流程。</Notice>;
  return <div className="section-stack">
    <Notice>先為核定資產申請工具任務，再分別提供工具包與啟用碼。客戶端完成收集後自動上傳至此專案；離線資料可稍後補傳。每項任務限一個裝置狀態，最長 72 小時。</Notice>
    <label>系統健診批次<select value={batch?.id || ""} onChange={e => setSelected(e.target.value)}>{!choices.length && <option value="">尚無 SHC 批次</option>}{choices.map(row => <option key={row.id} value={row.id}>{row.title}</option>)}</select></label>
    {batch && <ProjectBatch key={`${session.tenant.id}:${session.user.id}:${session.csrf_token}:${batch.id}`} batch={batch} />}
  </div>;
}

function ProjectBatch({ batch }: { batch: Row }) {
  const { session } = useSession();
  const action = useMutation();
  const options = useResource(`/internal/endpoint-health/deployment-options?batch_id=${batch.id}`);
  const deployments = useResource(`/internal/endpoint-health/deployments?batch_id=${batch.id}`);
  const [asset, setAsset] = useState("");
  const [deviceClass, setDeviceClass] = useState("PC");
  const [ttl, setTtl] = useState(24);
  const [category, setCategory] = useState("PC");
  const [notice, setNotice] = useState("");
  const canIssue = session?.roles.includes("engineer") && batch.engineer_id === session.user.id && !["approved", "delivered", "cancelled"].includes(batch.status);
  async function activation(row: Row) {
    const result = await action.mutate(`/internal/endpoint-health/deployments/${row.id}/activation`);
    if (!result) return;
    const url = URL.createObjectURL(new Blob([result.enrollment_token + "\n"], { type: "text/plain;charset=utf-8" }));
    action.clear();
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = "activation.txt"; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setNotice("啟用碼已產生並開始下載，請與工具包分開傳遞。若重新核發，前一次啟用碼立即失效。"); deployments.reload();
  }
  return <div className="section-stack">
    {options.error && <ErrorState error={options.error} retry={options.reload} />}
    {canIssue && <Card title="申請客戶健診工具"><form onSubmit={async e => {
      e.preventDefault(); setNotice("");
      const result = await action.mutate("/internal/endpoint-health/deployments", { batch_id: batch.id, asset_id: asset, device_class: deviceClass, ttl_hours: ttl });
      if (result) { deployments.reload(); setNotice("任務已建立。請下載對應工具包，並另行下載啟用碼。"); }
    }}>
      <label>核定資產 ID<select required value={asset} onChange={e => setAsset(e.target.value)}><option value="">選擇資產</option>{(options.data?.assets || []).map((id: string) => <option key={id} value={id}>{id}</option>)}</select></label>
      {options.data?.requires_tool_asset_id && <p>IP／網址沿用原檢測範圍；工具任務另需由專案管理者核定英數、底線或連字號組成的穩定資產 ID。</p>}
      <label>設備分類<select value={deviceClass} onChange={e => setDeviceClass(e.target.value)}><option value="PC">PC 電腦</option><option value="SERVER">SERVER 伺服器</option></select></label>
      <label>有效時數<input type="number" min={1} max={72} value={ttl} onChange={e => setTtl(Number(e.target.value))} /></label>
      <p>只收集基本系統、軟體與安全狀態模組；不自動擴大掃描範圍。需先取得客戶對收集範圍的授權。</p>
      <button className="button" disabled={!asset || action.pending}>建立下載申請</button>
    </form><MutationStatus action={action} success="操作已保存" /></Card>}
    {notice && <p role="status">{notice}</p>}
    {deployments.error && <ErrorState error={deployments.error} retry={deployments.reload} />}
    <Card title="工具任務與下載"><button className="button button-secondary" onClick={deployments.reload}>更新任務狀態</button>
      {!items(deployments.data).length && <p>尚無下載申請。</p>}
      {items(deployments.data).map(row => {
        const expired = Date.parse(row.expires_at) <= Date.now();
        return <article key={row.id} className="card" data-testid="endpoint-deployment">
          <h3>{row.asset_id} · {row.device_class}</h3><p>任務 {row.id.slice(0, 8)} · {row.revoked ? "已撤銷" : expired ? "已到期" : row.activated_at ? "裝置已綁定" : row.activation_issued ? "待客戶啟用" : "待核發啟用碼"}</p>
          <p>有效至 {dateTime(row.expires_at)} · 工具 {row.package_version} · 範圍 v{row.scope_version}</p>
          <details><summary>工具包完整性</summary><code style={{ overflowWrap: "anywhere" }}>{row.package_sha256}</code></details>
          {canIssue && !row.revoked && !expired && <div className="actions">
            <a className="button" href={`/api/internal/endpoint-health/deployments/${row.id}/download`} download>下載 {row.device_class} 工具包</a>
            {!row.activated_at && <button className="button button-secondary" disabled={action.pending} onClick={() => void activation(row)}>下載啟用碼</button>}
            <button className="button button-secondary" disabled={action.pending} onClick={async () => { if (await action.mutate(`/internal/endpoint-health/deployments/${row.id}/revoke`)) deployments.reload(); }}>撤銷任務</button>
          </div>}
        </article>;
      })}
    </Card>
    <Card title="資安健診結果"><div className="tabs" role="group" aria-label="設備結果分類">{[["PC", "PC 電腦"], ["SERVER", "SERVER 伺服器"], ["UNCLASSIFIED", "既有未分類"]].map(([value, label]) => <button key={value} aria-pressed={category === value} className={category === value ? "active" : ""} onClick={() => setCategory(value)}>{label}</button>)}</div><p>分類依平台核定任務，未分類的既有匯入不自動推測。結果為自動初判，尚未發布給客戶。</p></Card>
    <EndpointHealthBatch key={category} batch={batch} deviceClass={category} />
  </div>;
}
