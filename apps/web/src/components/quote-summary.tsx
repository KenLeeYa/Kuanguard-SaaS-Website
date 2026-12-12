"use client";
import { dateOnly, type Row } from "@/lib/api";
import { serviceName } from "@/lib/catalog";
import { Notice } from "./ui";

export function QuoteSummary({ previous, current, selected }: { previous: Row | null; current: Row; selected: string[] }) {
  const changes = [
    ["服務", (previous?.services || []).map(serviceName).join("、"), selected.map(serviceName).join("、") || "尚未選擇"],
    ["金額（TWD）", previous ? String(previous.amount_minor / 100) : "—", current.amount || (previous ? String(previous.amount_minor / 100) : "待填寫")],
    ["效期", previous ? dateOnly(previous.valid_until) : "—", current.valid_until || "待填寫"],
  ];
  return <div className="selection-summary"><strong>{previous ? `版本差異：原 v${previous.version} → 新版本` : "報價範圍與缺件摘要"}</strong>
    <div className="table-scroll"><table><caption className="sr-only">報價版本比較</caption><thead><tr><th>欄位</th>{previous && <th>原版本</th>}<th>本次內容</th></tr></thead><tbody>{changes.map(([label, before, after]) => <tr key={label}><th scope="row">{label}</th>{previous && <td>{before}</td>}<td>{after}</td></tr>)}</tbody></table></div>
    <Notice>數量、資產明細、複測次數、交付期限及條款尚未在此報價建立結構化核定資料，需與客戶確認並於專案範圍留存。服務勾選與總價不代表上述條件已核定。</Notice>
    <span>本次僅建立不可變報價版本；需客戶明確簽認後才會成立合約。</span>
  </div>;
}
