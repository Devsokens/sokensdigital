"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowDownToLine, ArrowUpFromLine, Loader2, Receipt, Scale } from "lucide-react";
import { cardClass, inputClass } from "@/components/admin/form-styles";
import { getFinanceDashboard, type AnalyticsPeriod } from "@/lib/api/finance";
import { formatFcfa } from "@/lib/format-currency";
import type { FinanceDashboard as FinanceDashboardData } from "@/lib/api/types";
import { useAutoRefresh } from "@/lib/admin/auto-refresh";
import { cn } from "@/lib/utils";

const PERIOD_LABELS: Record<AnalyticsPeriod, string> = {
  month: "Mois",
  quarter: "Trimestre",
  semester: "Semestre",
  year: "Année",
};
const MONTHS = ["Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"];

function indexOptions(period: AnalyticsPeriod): { value: number; label: string }[] {
  if (period === "month") return MONTHS.map((m, i) => ({ value: i + 1, label: m }));
  if (period === "quarter") return [1, 2, 3, 4].map((i) => ({ value: i, label: `T${i}` }));
  if (period === "semester") return [1, 2].map((i) => ({ value: i, label: `S${i}` }));
  return [];
}

function defaultIndex(period: AnalyticsPeriod) {
  const month = new Date().getMonth() + 1;
  if (period === "month") return month;
  if (period === "quarter") return Math.ceil(month / 3);
  if (period === "semester") return month <= 6 ? 1 : 2;
  return 1;
}

export function FinanceDashboard() {
  const thisYear = new Date().getFullYear();
  const [period, setPeriod] = useState<AnalyticsPeriod>("month");
  const [year, setYear] = useState(thisYear);
  const [index, setIndex] = useState(defaultIndex("month"));
  const [data, setData] = useState<FinanceDashboardData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () => getFinanceDashboard({ period, year, index }).then(setData),
    [period, year, index],
  );

  useAutoRefresh(() => load().catch(() => {}), ["finance", "treasury"]);
  useEffect(() => {
    load().catch(() => setError("Impossible de charger le tableau de bord financier."));
  }, [load]);

  function changePeriod(next: AnalyticsPeriod) {
    setPeriod(next);
    setIndex(defaultIndex(next));
  }

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!data) {
    return (
      <div className="flex justify-center py-16">
        <Loader2 className="size-6 animate-spin text-neutral-400" />
      </div>
    );
  }

  const disbursementRows = Object.entries(data.disbursements_by_project ?? data.executed_disbursements_by_project ?? {});
  const chargeRows = Object.entries(data.charges_by_category ?? {});
  const net = Number(data.net ?? 0);
  const periodTaxes = data.taxes?.period;
  const years = Array.from({ length: 6 }, (_, i) => thisYear - 4 + i);

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Analytique & Reporting</h1>
          <p className="text-sm text-neutral-500">
            Période : <span className="font-medium text-neutral-800">{data.period?.label}</span>
            {data.period && ` (du ${new Date(data.period.start).toLocaleDateString("fr-FR")} au ${new Date(data.period.end).toLocaleDateString("fr-FR")})`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-full bg-neutral-100 p-0.5">
            {(Object.keys(PERIOD_LABELS) as AnalyticsPeriod[]).map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => changePeriod(p)}
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium transition-colors",
                  period === p ? "bg-white text-neutral-900 shadow-sm" : "text-neutral-500 hover:text-neutral-800",
                )}
              >
                {PERIOD_LABELS[p]}
              </button>
            ))}
          </div>
          {period !== "year" && (
            <select value={index} onChange={(e) => setIndex(Number(e.target.value))} className={cn(inputClass, "w-auto py-1.5")} aria-label="Période">
              {indexOptions(period).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          )}
          <select value={year} onChange={(e) => setYear(Number(e.target.value))} className={cn(inputClass, "w-auto py-1.5")} aria-label="Année">
            {years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </div>
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi icon={ArrowDownToLine} tone="text-emerald-600" label="Total encaissé" hint="Versements clients reçus" value={formatFcfa(data.cashed_in ?? 0)} />
        <Kpi icon={ArrowUpFromLine} tone="text-rose-600" label="Total décaissé" hint="Besoins exécutés" value={formatFcfa(data.paid_out ?? 0)} />
        <Kpi icon={Receipt} tone="text-amber-600" label="Charges" hint="Charges mensuelles saisies" value={formatFcfa(data.charges ?? 0)} />
        <Kpi
          icon={Scale}
          tone={net >= 0 ? "text-emerald-600" : "text-rose-600"}
          label="Solde de la période"
          hint="Encaissé − décaissé − charges"
          value={formatFcfa(net)}
        />
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <div data-tour="module-finance-dashboard" className={cardClass}>
          <p className="text-xs text-neutral-500">Trésorerie brute (compte 512, à ce jour)</p>
          <p className="mt-1 text-2xl font-semibold text-neutral-900">{formatFcfa(data.cash_balance)}</p>
        </div>
        <div className={cardClass}>
          <p className="text-xs text-neutral-500">Résultat comptable de la période (produits − charges)</p>
          <p className="mt-1 text-2xl font-semibold text-neutral-900">{formatFcfa(data.gross_result)}</p>
        </div>
        <div className={cardClass}>
          <p className="text-xs text-neutral-500">DSO moyen (délai de paiement)</p>
          <p className="mt-1 text-2xl font-semibold text-neutral-900">{data.dso_days !== null ? `${data.dso_days} j` : "—"}</p>
        </div>
      </div>

      <div className="mb-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className={cardClass}>
          <div className="mb-3 flex items-center justify-between">
            <p className="text-sm font-medium text-neutral-900">Charges par catégorie</p>
            <Link href="/admin/finance/charges" className="text-xs text-primary hover:underline">Gérer les charges</Link>
          </div>
          {chargeRows.length === 0 ? (
            <p className="text-sm text-neutral-400">Aucune charge sur la période.</p>
          ) : (
            <ul className="space-y-1.5 text-sm">
              {chargeRows.map(([name, amount]) => (
                <li key={name} className="flex justify-between text-neutral-700">
                  <span>{name}</span>
                  <span className="text-neutral-900">{formatFcfa(amount)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className={cardClass}>
          <p className="mb-3 text-sm font-medium text-neutral-900">Décaissements exécutés par projet</p>
          {disbursementRows.length === 0 ? (
            <p className="text-sm text-neutral-400">Aucun décaissement sur la période.</p>
          ) : (
            <ul className="space-y-1.5 text-sm">
              {disbursementRows.map(([project, total]) => (
                <li key={project} className="flex justify-between text-neutral-700">
                  <span>{project}</span>
                  <span className="text-neutral-900">{formatFcfa(total)}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {data.taxes && (
        <div className={`${cardClass} mb-6`}>
          <p className="mb-1 text-sm font-medium text-neutral-900">Taxes collectées sur les factures</p>
          <p className="mb-4 text-xs text-neutral-400">Factures émises (hors brouillons) — montants dus à l&apos;État.</p>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {([
              [data.period?.label ?? "Période", periodTaxes ?? data.taxes.this_year],
              ["Depuis le début", data.taxes.all_time],
            ] as const).map(([label, t]) => (
              <div key={label} className="rounded-lg border border-neutral-100 p-4">
                <p className="mb-2 text-xs font-semibold tracking-wide text-neutral-500 uppercase">
                  {label} · {t.invoices} facture{t.invoices > 1 ? "s" : ""}
                </p>
                <dl className="space-y-1 text-sm">
                  <div className="flex justify-between"><dt className="text-neutral-500">Montant HT</dt><dd className="text-neutral-900">{formatFcfa(t.amount_ht)}</dd></div>
                  <div className="flex justify-between"><dt className="text-neutral-500">TPS</dt><dd className="text-neutral-900">{formatFcfa(t.vat)}</dd></div>
                  <div className="flex justify-between"><dt className="text-neutral-500">CSS</dt><dd className="text-neutral-900">{formatFcfa(t.css)}</dd></div>
                  {Object.entries(t.extra).map(([name, amount]) => (
                    <div key={name} className="flex justify-between"><dt className="text-neutral-500">{name}</dt><dd className="text-neutral-900">{formatFcfa(amount)}</dd></div>
                  ))}
                  <div className="flex justify-between border-t border-neutral-100 pt-1.5 font-semibold"><dt className="text-neutral-900">Total des taxes</dt><dd className="text-neutral-900">{formatFcfa(t.total_taxes)}</dd></div>
                  <div className="flex justify-between text-xs"><dt className="text-neutral-400">Montant TTC facturé</dt><dd className="text-neutral-500">{formatFcfa(t.amount_ttc)}</dd></div>
                </dl>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function Kpi({
  icon: Icon, tone, label, hint, value,
}: { icon: React.ComponentType<{ className?: string }>; tone: string; label: string; hint: string; value: string }) {
  return (
    <div className={cardClass}>
      <p className="flex items-center gap-1.5 text-xs text-neutral-500">
        <Icon className={cn("size-3.5", tone)} /> {label}
      </p>
      <p className={cn("mt-1 text-2xl font-semibold", tone)}>{value}</p>
      <p className="mt-0.5 text-[11px] text-neutral-400">{hint}</p>
    </div>
  );
}
