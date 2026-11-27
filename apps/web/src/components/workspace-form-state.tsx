"use client";
import { useEffect, useState } from "react";
import { useDirtyForm } from "@/lib/api";

/** Form values stay in the DOM; only lifecycle labels are tracked in memory. */
export function WorkspaceFormState() {
  const [state, setState] = useState({ dirty: 0, saving: 0, conflict: 0, saved: false });
  useDirtyForm(state.dirty > 0 || state.saving > 0 || state.conflict > 0);
  useEffect(() => {
    const forms = new Map<HTMLFormElement, string>();
    let saved = false;
    const refresh = () => {
      for (const form of forms.keys()) if (!form.isConnected) forms.delete(form);
      const labels = [...forms.values()];
      setState({ dirty: labels.filter(x => x === "dirty").length, saving: labels.filter(x => x === "saving").length, conflict: labels.filter(x => x === "conflict").length, saved });
    };
    const input = (event: Event) => {
      const element = event.target as HTMLElement;
      const form = element.closest("form");
      if (!form || !form.closest(".workspace") || form.dataset.formState === "ignore" || form.querySelector('input[type="search"],input[name="q"]')) return;
      forms.set(form, "dirty"); saved = false; refresh();
    };
    const mutation = (event: Event) => {
      const { form, status } = (event as CustomEvent).detail;
      if (!(form instanceof HTMLFormElement) || !form.closest(".workspace")) return;
      if (status === "saved") { if (forms.get(form) === "saving") { forms.delete(form); saved = true; } }
      else forms.set(form, status);
      refresh();
    };
    const observer = new MutationObserver(() => { if ([...forms.keys()].some(form => !form.isConnected)) refresh(); });
    observer.observe(document.body, { childList: true, subtree: true });
    document.addEventListener("input", input, true); document.addEventListener("change", input, true);
    window.addEventListener("kuanguard:form-state", mutation);
    return () => { observer.disconnect(); document.removeEventListener("input", input, true); document.removeEventListener("change", input, true); window.removeEventListener("kuanguard:form-state", mutation); };
  }, []);
  return <p className="form-lifecycle" role="status">{state.saving ? "正在處理，請等待伺服器確認…" : state.conflict ? "版本衝突，尚未儲存；請重新讀取並比較後再送出。" : state.dirty ? "有尚未儲存的輸入；內容僅暫留本頁。" : state.saved ? "操作已完成，請以下方結果確認儲存或發布狀態。" : ""}</p>;
}
