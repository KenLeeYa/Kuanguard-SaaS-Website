"use client";

import { useState } from "react";
import { dateTime, items, useMutation, useResource } from "@/lib/api";
import { Card, DataTable, ErrorState, MutationStatus, Notice } from "./ui";

export function EndpointUploadGrants({ batchId }: { batchId: string }) {
  const grants = useResource(`/internal/endpoint-health/grants?batch_id=${encodeURIComponent(batchId)}`);
  const action = useMutation();
  const [asset, setAsset] = useState("");
  const [token, setToken] = useState("");
  return <Card title="工具自動上傳授權">
    <p>輸入此批次已登錄的資產 ID，核發一小時有效的專用授權。工具可離線保存，恢復連線後再使用有效授權補傳。</p>
    <label>授權資產 ID<input value={asset} onChange={event => setAsset(event.target.value)} maxLength={64} autoComplete="off" /></label>
    <button className="button" disabled={!asset || action.pending} onClick={async () => {
      setToken("");
      const issued = await action.mutate("/internal/endpoint-health/grants", { batch_id: batchId, asset_id: asset, ttl_seconds: 3600 });
      if (issued) { setToken(issued.token); grants.reload(); action.clear(); }
    }}>核發上傳授權</button>
    <MutationStatus action={action} />
    {token && <div><Notice tone="warning">授權值只顯示這一次。請放入工具指定的環境變數，不要貼進報告或日誌。</Notice>
      <label>一次性顯示的上傳授權<input type="password" readOnly value={token} autoComplete="off" /></label>
      <button className="button button-secondary" onClick={async () => {
        try { await navigator.clipboard.writeText(token); setToken(""); } catch { /* Keep the value available for manual selection. */ }
      }}>複製授權並隱藏</button><button className="button button-secondary" onClick={() => setToken("")}>隱藏授權</button></div>}
    {grants.error && <ErrorState error={grants.error} retry={grants.reload} />}
    <DataTable title="已核發的工具授權" rows={items(grants.data)} columns={[
      { key: "asset_id", title: "資產" }, { key: "expires_at", title: "有效期限", render: row => dateTime(row.expires_at) },
      { key: "revoked", title: "狀態", render: row => row.revoked ? "已撤銷" : "依有效期限與任務授權檢查" },
      { key: "action", title: "操作", render: row => <button className="button button-secondary" disabled={row.revoked || action.pending} onClick={async () => {
        if (await action.mutate(`/internal/endpoint-health/grants/${row.id}/revoke`, {})) { setToken(""); grants.reload(); }
      }}>撤銷授權</button> },
    ]} />
  </Card>;
}
