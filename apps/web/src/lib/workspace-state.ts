"use client";
import { useEffect, useState } from "react";
import { useSession } from "./api";
import { useSearchParams } from "next/navigation";
import { confirmFormNavigation } from "./api";

// Only non-sensitive context identifiers belong in browser history.
export function useWorkspaceParam(key: "tab" | "page" | "batch" | "lead" | "view" | "sort" | "order" | "severity" | "status" | "service" | "layout" | "kind" | "urgency" | "schedule" | "week", fallback = "") {
  const params = useSearchParams();
  const value = params.get(key) || fallback;
  const set = (next: string) => {
    if (!confirmFormNavigation()) return;
    const url = new URL(window.location.href);
    if (next) url.searchParams.set(key, next); else url.searchParams.delete(key);
    window.history.pushState(null, "", url.pathname + url.search);
  };
  return [value, set] as const;
}

// Persist only validated presentation enums/column keys, never record contents or searches.
export function useWorkspacePreferences(name: string, allowed: Record<string, readonly string[]>) {
  const { session } = useSession();
  const scope = session ? `${session.tenant.id}:${session.user.id}:${session.partner_id || ""}:${session.delegated === true}` : "anonymous";
  const storageKey = `kuanguard:view:${scope}:${name}`;
  const [values, setValues] = useState<Record<string, string>>({});
  const validate = (input: unknown) => {
    const clean: Record<string, string> = {};
    if (input && typeof input === "object" && !Array.isArray(input)) for (const [key, value] of Object.entries(input)) if (typeof value === "string" && allowed[key]?.includes(value)) clean[key] = value;
    return clean;
  };
  useEffect(() => {
    try { setValues(validate(JSON.parse(sessionStorage.getItem(storageKey) || "{}"))); } catch { setValues({}); }
  }, [storageKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = (next: Record<string, string>) => {
    const clean = validate(next); setValues(clean);
    try { sessionStorage.setItem(storageKey, JSON.stringify(clean)); } catch { /* Optional presentation preference. */ }
  };
  return [values, save] as const;
}
