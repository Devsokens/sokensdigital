"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, Building2, Loader2, Pencil, Plus, Search, Trash2, Zap } from "lucide-react";
import { getAuditLogFacets, listAuditLogs, listDepartments, type AuditLogFilters } from "@/lib/api/hr";
import type { AuditLogEntry, Department } from "@/lib/api/types";
import { inputClass } from "@/components/admin/form-styles";
import { useAutoRefresh } from "@/lib/admin/auto-refresh";

/* Journal d'activité (Super-Admin) : toutes les écritures de la plateforme
 * (créations, modifications, suppressions, actions métier) avec leur auteur,
 * son département au moment de l'action et le module concerné. Filtres
 * appliqués côté serveur ; pagination « Afficher plus ». */

const MODULE_LABELS: Record<string, string> = {
  finance: "Finance et comptabilité",
  tresorerie: "Trésorerie",
  marketing: "Marketing et commercial",
  abonnements: "Abonnements",
  achats: "Achats",
  projets: "Projets",
  rh: "Ressources humaines",
  support: "Support",
  plateforme: "Plateforme (utilisateurs, paramètres…)",
};

const ACTION_LABELS: Record<string, string> = {
  CREATION: "a créé",
  MODIFICATION: "a modifié",
  SUPPRESSION: "a supprimé",
  DELETE: "a supprimé",
};

function actionVerb(action: string) {
  return ACTION_LABELS[action] ?? `a effectué « ${action.toLowerCase()} » sur`;
}

function actionStyle(action: string) {
  if (action === "CREATION") return { icon: Plus, cls: "bg-emerald-100 text-emerald-700" };
  if (action === "MODIFICATION") return { icon: Pencil, cls: "bg-sky-100 text-sky-700" };
  if (action === "SUPPRESSION" || action === "DELETE" || action.includes("SUPPRIM")) return { icon: Trash2, cls: "bg-red-100 text-red-700" };
  return { icon: Zap, cls: "bg-amber-100 text-amber-700" };
}

/** Libellé lisible de l'objet : libellé enregistré, sinon champ parlant des données supprimées. */
function readableLabel(entry: AuditLogEntry): string | null {
  const label = entry.details?.label;
  if (typeof label === "string" && label) return label;
  const data = entry.details?.deleted_data as Record<string, unknown> | undefined;
  if (!data) return null;
  for (const key of ["number", "reference", "name", "title", "email"]) {
    if (typeof data[key] === "string" && data[key]) return data[key] as string;
  }
  if (typeof data.first_name === "string" || typeof data.last_name === "string") {
    return `${data.first_name ?? ""} ${data.last_name ?? ""}`.trim() || null;
  }
  return null;
}

export function AuditLogList() {
  const [logs, setLogs] = useState<AuditLogEntry[] | null>(null);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [facets, setFacets] = useState<{ modules: string[]; actions: string[]; entity_types: string[] }>({ modules: [], actions: [], entity_types: [] });
  const [filters, setFilters] = useState<AuditLogFilters>({});
  const [searchInput, setSearchInput] = useState("");

  useEffect(() => {
    listDepartments().then((d) => setDepartments(d.results)).catch(() => {});
    getAuditLogFacets().then(setFacets).catch(() => {});
  }, []);

  // Recherche : envoyée 400 ms après la dernière frappe.
  useEffect(() => {
    const t = window.setTimeout(() => setFilters((f) => (f.search === searchInput.trim() ? f : { ...f, search: searchInput.trim() })), 400);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  const load = useCallback(async () => {
    try {
      const data = await listAuditLogs({ ...filters, page: 1 });
      setLogs(data.results);
      setCount(data.count);
      setPage(1);
      setHasMore(Boolean(data.next));
      setError(null);
    } catch {
      setError("Impossible de charger le journal d'activité.");
    }
  }, [filters]);

  useEffect(() => {
    load();
  }, [load]);
  useAutoRefresh(() => load());

  async function loadMore() {
    setLoadingMore(true);
    try {
      const data = await listAuditLogs({ ...filters, page: page + 1 });
      setLogs((l) => [...(l ?? []), ...data.results]);
      setPage(page + 1);
      setHasMore(Boolean(data.next));
    } finally {
      setLoadingMore(false);
    }
  }

  const set = (key: keyof AuditLogFilters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setFilters((f) => ({ ...f, [key]: e.target.value }));
  const selectCls = `${inputClass} w-auto py-2`;

  return (
    <div>
      <h1 className="mb-1 text-2xl font-semibold text-neutral-900">Journal d&apos;activité</h1>
      <p data-tour="module-rh-audit" className="mb-6 text-sm text-neutral-500">
        Toutes les actions faites sur la plateforme (créations, modifications, suppressions, validations…), avec leur auteur et son département. Lecture seule.
      </p>

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex max-w-[320px] min-w-48 flex-1 items-center gap-2 rounded-lg border border-neutral-200 bg-white px-3 py-2">
          <Search className="size-3.5 shrink-0 text-neutral-400" />
          <input
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Rechercher (auteur, objet, action)"
            className="w-full min-w-0 border-0 bg-transparent text-sm text-neutral-700 outline-none placeholder:text-neutral-400"
          />
        </div>
        <select value={filters.department ?? ""} onChange={set("department")} className={selectCls} aria-label="Département">
          <option value="">Tous les départements</option>
          {departments.map((d) => (
            <option key={d.id} value={d.id}>{d.name}</option>
          ))}
          <option value="none">Sans département</option>
        </select>
        <select value={filters.module ?? ""} onChange={set("module")} className={selectCls} aria-label="Module">
          <option value="">Tous les modules</option>
          {facets.modules.map((m) => (
            <option key={m} value={m}>{MODULE_LABELS[m] ?? m}</option>
          ))}
        </select>
        <select value={filters.action ?? ""} onChange={set("action")} className={selectCls} aria-label="Action">
          <option value="">Toutes les actions</option>
          {facets.actions.map((a) => (
            <option key={a} value={a}>{a === "DELETE" ? "SUPPRESSION (données)" : a}</option>
          ))}
        </select>
        <select value={filters.entity_type ?? ""} onChange={set("entity_type")} className={selectCls} aria-label="Type d'objet">
          <option value="">Tous les objets</option>
          {facets.entity_types.map((t) => (
            <option key={t} value={t}>{t}</option>
          ))}
        </select>
        <label className="flex items-center gap-1.5 text-xs text-neutral-500">
          Du <input type="date" value={filters.date_from ?? ""} onChange={set("date_from")} className={selectCls} />
        </label>
        <label className="flex items-center gap-1.5 text-xs text-neutral-500">
          au <input type="date" value={filters.date_to ?? ""} onChange={set("date_to")} className={selectCls} />
        </label>
        <span className="ml-auto flex items-center gap-1.5 text-xs text-neutral-400">
          <Activity className="size-3.5" /> {count} action{count > 1 ? "s" : ""}
        </span>
      </div>

      {error ? (
        <p className="text-sm text-destructive">{error}</p>
      ) : !logs ? (
        <div className="flex justify-center py-16">
          <Loader2 className="size-6 animate-spin text-neutral-400" />
        </div>
      ) : (
        <div className="rounded-xl border border-neutral-200 bg-white px-4 py-2 shadow-sm sm:px-6">
          {logs.map((log) => {
            const label = readableLabel(log);
            const { icon: Icon, cls } = actionStyle(log.action);
            const author = log.user ? `${log.user.first_name} ${log.user.last_name}`.trim() || log.user.email : "Système";
            return (
              <div key={log.id} className="flex gap-3 border-b border-neutral-100 py-3.5 last:border-0 sm:gap-4">
                <span className="w-20 shrink-0 pt-1 font-mono text-xs text-neutral-400 sm:w-24">
                  {new Date(log.created_at).toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", year: "2-digit" })}
                  <br />
                  {new Date(log.created_at).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}
                </span>
                <span className={`flex size-[30px] shrink-0 items-center justify-center rounded-full ${cls}`}>
                  <Icon className="size-3.5" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-neutral-900">
                    <strong className="font-semibold">{author}</strong> {actionVerb(log.action)}{" "}
                    {label ? <strong className="font-semibold">{label}</strong> : <span>un objet</span>}{" "}
                    <span className="text-neutral-400">({log.entity_type})</span>
                  </p>
                  <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-neutral-500">
                    {log.department_name && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-neutral-100 px-2 py-0.5 text-neutral-700">
                        <Building2 className="size-3" /> {log.department_name}
                      </span>
                    )}
                    {log.module && <span className="rounded-full border border-neutral-200 px-2 py-0.5">{MODULE_LABELS[log.module] ?? log.module}</span>}
                    {log.user?.email && <span>{log.user.email}</span>}
                    {log.user_roles && log.user_roles.length > 0 && <span>· {log.user_roles.join(", ")}</span>}
                    {log.ip_address && <span className="font-mono text-neutral-400">· {log.ip_address}</span>}
                  </p>
                </div>
              </div>
            );
          })}
          {logs.length === 0 && <p className="py-8 text-center text-neutral-400">Aucune action pour ces filtres.</p>}
          {hasMore && (
            <div className="flex justify-center py-3">
              <button type="button" onClick={loadMore} disabled={loadingMore} className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 px-4 py-1.5 text-sm text-neutral-700 hover:bg-neutral-50 disabled:opacity-50">
                {loadingMore && <Loader2 className="size-3.5 animate-spin" />} Afficher plus
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
