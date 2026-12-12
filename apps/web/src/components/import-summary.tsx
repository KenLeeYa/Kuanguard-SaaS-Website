"use client";
import { items, type Row } from "@/lib/api";
export function ImportSummary({ preview }: { preview: Row }) {
  const metadata = preview.metadata || {};
  const planned = new Set<string>(metadata.planned_assets || []);
  const counts = [
    ["原始紀錄", metadata.raw_rows ?? "未取得"],
    ["去重後成功實例", metadata.valid_rows ?? "未取得"],
    ["重複紀錄", metadata.duplicate_rows ?? "未取得"],
    ["解析錯誤", items(preview.errors).length || (Array.isArray(preview.errors) ? preview.errors.length : "未取得")],
    ["範圍外實例", metadata.planned_assets ? items(preview.findings).filter(row => !planned.has(row.asset)).length : "未取得"],
    ["未完成覆蓋資產", items(preview.coverage).filter(row => row.status !== "completed").length],
  ];
  return <><dl className="detail-list">{counts.map(([label, value]) => <div key={String(label)}><dt>{label}</dt><dd>{value}</dd></div>)}</dl><p className="form-help">解析成功不代表執行成功。失敗檔案採整檔拒絕，不將錯誤筆數推算成成功資料；範圍外結果不擴大核定分母。Parser：{preview.parser_version || "未取得"}。</p></>;
}
