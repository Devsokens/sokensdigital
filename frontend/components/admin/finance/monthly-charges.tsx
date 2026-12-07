"use client";

import { useEffect, useState } from "react";
import { Loader2, Plus, Repeat, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { ConfirmModal } from "@/components/admin/confirm-modal";
import { inputClass, labelClass } from "@/components/admin/form-styles";
import {
  CHARGE_CATEGORIES, createMonthlyCharge, deleteMonthlyCharge, listMonthlyCharges, updateMonthlyCharge,
  type MonthlyCharge,
} from "@/lib/api/finance";
import { formatFcfa } from "@/lib/format-currency";
import { useAutoRefresh } from "@/lib/admin/auto-refresh";

const monthLabel = (iso: string) => new Date(iso).toLocaleDateString("fr-FR", { month: "long", year: "numeric" });

/** Charges mensuelles (loyer, salaires, énergie…) : alimentent l'analytique Finance. */
export function MonthlyCharges() {
  const [charges, setCharges] = useState<MonthlyCharge[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Partial<MonthlyCharge> | null>(null);
  const [toDelete, setToDelete] = useState<MonthlyCharge | null>(null);

  useAutoRefresh(() => load(), ["finance"]);
  async function load() {
    try {
      const res = await listMonthlyCharges();
      setCharges(res.results);
    } catch {
      setError("Impossible de charger les charges.");
    }
  }

  useEffect(() => {
    load();
  }, []);

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!charges) {
    return (
      <div className="flex justify-center py-16">
        <Loader2 className="size-6 animate-spin text-neutral-400" />
      </div>
    );
  }

  const thisMonth = new Date().toISOString().slice(0, 7) + "-01";
  const monthlyTotal = charges
    .filter((c) => (c.recurring ? c.month <= thisMonth && (!c.end_month || thisMonth <= c.end_month) : c.month === thisMonth))
    .reduce((sum, c) => sum + Number(c.amount), 0);

  return (
    <div>
      <div className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-neutral-900">Charges mensuelles</h1>
          <p className="max-w-2xl text-sm text-neutral-500">
            Loyer, salaires, électricité, abonnements… Une charge récurrente compte chaque mois jusqu&apos;à son dernier
            mois. Elles apparaissent dans l&apos;Analytique (par mois, trimestre, semestre ou année).
          </p>
        </div>
        <Button onClick={() => setEditing({ recurring: true, category: "AUTRE", month: thisMonth })} className="gap-1.5 rounded-full px-4">
          <Plus className="size-4" /> Nouvelle charge
        </Button>
      </div>

      <div className="mb-4 rounded-xl border border-neutral-200 bg-white p-4 shadow-sm">
        <p className="text-xs text-neutral-500">Charges du mois en cours</p>
        <p className="mt-1 text-2xl font-semibold text-neutral-900">{formatFcfa(monthlyTotal)}</p>
      </div>

      <div className="overflow-x-auto rounded-xl border border-neutral-200 shadow-sm">
        <table className="table-responsive w-full text-sm">
          <thead className="bg-neutral-50 text-left text-xs text-neutral-500 uppercase">
            <tr>
              <th className="px-4 py-3 font-medium">Charge</th>
              <th className="px-4 py-3 font-medium">Catégorie</th>
              <th className="px-4 py-3 font-medium">Montant</th>
              <th className="px-4 py-3 font-medium">Période</th>
              <th className="px-4 py-3 font-medium" />
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {charges.map((c) => (
              <tr key={c.id} onClick={() => setEditing(c)} className="cursor-pointer hover:bg-neutral-50">
                <td className="px-4 py-3 text-neutral-900" data-label="Charge">{c.label}</td>
                <td className="px-4 py-3 text-neutral-600" data-label="Catégorie">{c.category_display}</td>
                <td className="px-4 py-3 whitespace-nowrap text-neutral-900" data-label="Montant">
                  {formatFcfa(c.amount)}{c.recurring && <span className="text-xs text-neutral-400"> /mois</span>}
                </td>
                <td className="px-4 py-3 text-neutral-600" data-label="Période">
                  {c.recurring ? (
                    <span className="inline-flex items-center gap-1">
                      <Repeat className="size-3.5 text-neutral-400" />
                      Depuis {monthLabel(c.month)}{c.end_month ? ` jusqu'à ${monthLabel(c.end_month)}` : ""}
                    </span>
                  ) : (
                    monthLabel(c.month)
                  )}
                </td>
                <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                  <button type="button" onClick={() => setToDelete(c)} aria-label="Supprimer" className="text-neutral-400 hover:text-destructive">
                    <Trash2 className="size-4" />
                  </button>
                </td>
              </tr>
            ))}
            {charges.length === 0 && (
              <tr><td colSpan={5} className="px-4 py-8 text-center text-neutral-400">Aucune charge saisie.</td></tr>
            )}
          </tbody>
        </table>
      </div>

      {editing && (
        <Sheet open onOpenChange={(o) => !o && setEditing(null)}>
          <SheetContent title={editing.id ? "Modifier la charge" : "Nouvelle charge"}>
            <ChargeForm
              initial={editing}
              onSaved={() => {
                setEditing(null);
                load();
              }}
            />
          </SheetContent>
        </Sheet>
      )}

      {toDelete && (
        <ConfirmModal
          open
          onOpenChange={(o) => !o && setToDelete(null)}
          title="Supprimer la charge"
          description={`« ${toDelete.label} » sera retirée de l'analytique.`}
          confirmLabel="Supprimer"
          onConfirm={async () => {
            await deleteMonthlyCharge(toDelete.id);
            setToDelete(null);
            load();
          }}
        />
      )}
    </div>
  );
}

function ChargeForm({ initial, onSaved }: { initial: Partial<MonthlyCharge>; onSaved: () => void }) {
  const [form, setForm] = useState({
    label: initial.label ?? "",
    category: initial.category ?? "AUTRE",
    amount: initial.amount ?? "",
    month: (initial.month ?? new Date().toISOString().slice(0, 10)).slice(0, 7),
    recurring: initial.recurring ?? true,
    end_month: initial.end_month ? initial.end_month.slice(0, 7) : "",
    notes: initial.notes ?? "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    const data = {
      label: form.label,
      category: form.category,
      amount: form.amount,
      month: `${form.month}-01`,
      recurring: form.recurring,
      end_month: form.recurring && form.end_month ? `${form.end_month}-01` : null,
      notes: form.notes,
    };
    try {
      if (initial.id) await updateMonthlyCharge(initial.id, data);
      else await createMonthlyCharge(data);
      onSaved();
    } catch (err) {
      const body = (err as { body?: Record<string, unknown> })?.body;
      const first = body && Object.values(body)[0];
      setError(Array.isArray(first) && typeof first[0] === "string" ? first[0] : "Enregistrement impossible.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">{error}</p>}
      <label className="block">
        <span className={labelClass}>Libellé</span>
        <input required value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} placeholder="Loyer du bureau" className={inputClass} />
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className={labelClass}>Catégorie</span>
          <select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} className={inputClass}>
            {Object.entries(CHARGE_CATEGORIES).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="block">
          <span className={labelClass}>Montant (FCFA){form.recurring ? " par mois" : ""}</span>
          <input required type="number" min={1} step="1" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} className={inputClass} />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm text-neutral-700">
        <input type="checkbox" checked={form.recurring} onChange={(e) => setForm({ ...form, recurring: e.target.checked })} />
        Charge récurrente (chaque mois)
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className={labelClass}>{form.recurring ? "Premier mois" : "Mois"}</span>
          <input required type="month" value={form.month} onChange={(e) => setForm({ ...form, month: e.target.value })} className={inputClass} />
        </label>
        {form.recurring && (
          <label className="block">
            <span className={labelClass}>Dernier mois (facultatif)</span>
            <input type="month" value={form.end_month} onChange={(e) => setForm({ ...form, end_month: e.target.value })} className={inputClass} />
          </label>
        )}
      </div>
      <label className="block">
        <span className={labelClass}>Notes</span>
        <textarea rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} className={inputClass} />
      </label>
      <Button type="submit" disabled={saving} className="w-full rounded-full">
        {saving ? <Loader2 className="size-4 animate-spin" /> : "Enregistrer"}
      </Button>
    </form>
  );
}
