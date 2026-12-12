"use client";
import { useEffect, useState } from "react";
import Link from "./guarded-link";

type Destination = { href: string; label: string };
// Only fixed, authorized navigation paths are stored. No project titles, queries or evidence.
export function WorkspaceShortcuts({ scope, current, destinations }: { scope: string; current?: string; destinations: Destination[] }) {
  const [favorites, setFavorites] = useState<string[]>([]);
  const [recent, setRecent] = useState<string[]>([]);
  const key = `kuanguard:navigation:${scope}`;
  const allowed = new Set(destinations.map(d => d.href));
  useEffect(() => {
    let saved: { favorites?: string[]; recent?: string[] } = {};
    try { saved = JSON.parse(sessionStorage.getItem(key) || "{}"); } catch { /* Storage may be disabled. */ }
    const valid = (value: unknown) => Array.isArray(value) ? value.filter((v): v is string => typeof v === "string" && allowed.has(v)).slice(0, 5) : [];
    const nextFavorites = valid(saved.favorites);
    const nextRecent = [...(current && allowed.has(current) ? [current] : []), ...valid(saved.recent).filter(p => p !== current)].slice(0, 5);
    setFavorites(nextFavorites); setRecent(nextRecent);
    try { sessionStorage.setItem(key, JSON.stringify({ favorites: nextFavorites, recent: nextRecent })); } catch { /* Memory-only navigation remains usable. */ }
  }, [key, current]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = () => {
    if (!current || !allowed.has(current)) return;
    const next = favorites.includes(current) ? favorites.filter(p => p !== current) : [current, ...favorites].slice(0, 5);
    setFavorites(next);
    try { sessionStorage.setItem(key, JSON.stringify({ favorites: next, recent })); } catch { /* Optional preference storage. */ }
  };
  return <div className="workspace-shortcuts">{current && allowed.has(current) && <button type="button" className="button button-secondary" aria-pressed={favorites.includes(current)} onClick={toggle}>{favorites.includes(current) ? "移除目前功能收藏" : "收藏目前功能"}</button>}{[["收藏", favorites], ["最近使用", recent]] .map(([label, paths]) => <details key={String(label)}><summary>{String(label)}</summary><ul>{(paths as string[]).filter(p => allowed.has(p)).map(p => <li key={p}><Link href={p}>{destinations.find(d => d.href === p)?.label}</Link></li>)}</ul></details>)}</div>;
}
