"use client";

import { Plus, Trash2 } from "lucide-react";
import { inputClass } from "@/components/admin/form-styles";
import type { DocumentTax } from "@/lib/api/types";

/** Liste des taxes des devis et factures : ajouter, modifier, supprimer.
 * Chaque taxe est calculée sur le HT et ajoutée au TTC des nouveaux
 * documents ; les documents déjà émis gardent les leurs. */
export function TaxListEditor({
  value,
  onChange,
  disabled,
}: {
  value: DocumentTax[];
  onChange: (taxes: DocumentTax[]) => void;
  disabled?: boolean;
}) {
  const update = (index: number, patch: Partial<DocumentTax>) =>
    onChange(value.map((tax, i) => (i === index ? { ...tax, ...patch } : tax)));
  const total = value.reduce((sum, tax) => sum + (Number(String(tax.percent).replace(",", ".")) || 0), 0);

  return (
    <div>
      <div className="space-y-2">
        {value.length === 0 && (
          <p className="rounded-lg border border-dashed border-neutral-200 px-3 py-2.5 text-xs text-neutral-500">
            Aucune taxe : les nouveaux devis et factures sortiront hors taxes.
          </p>
        )}
        {value.map((tax, i) => (
          <div key={i} className="grid grid-cols-[minmax(0,1fr)_96px_auto] items-center gap-2">
            <input
              value={tax.name}
              disabled={disabled}
              onChange={(e) => update(i, { name: e.target.value })}
              placeholder="Nom (TVA, CSS, taxe communale…)"
              aria-label="Nom de la taxe"
              className={inputClass}
            />
            <div className="relative">
              <input
                type="text"
                inputMode="decimal"
                value={tax.percent}
                disabled={disabled}
                onChange={(e) => update(i, { percent: e.target.value.replace(/[^0-9.,]/g, "") })}
                placeholder="0"
                aria-label={`Taux de ${tax.name || "la taxe"} en %`}
                className={`${inputClass} pr-7`}
              />
              <span className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 text-xs text-neutral-400">%</span>
            </div>
            {!disabled && (
              <button
                type="button"
                onClick={() => onChange(value.filter((_, j) => j !== i))}
                aria-label={`Supprimer ${tax.name || "la taxe"}`}
                title="Supprimer cette taxe"
                className="flex size-10 items-center justify-center rounded-lg text-neutral-400 hover:bg-destructive/5 hover:text-destructive"
              >
                <Trash2 className="size-4" />
              </button>
            )}
          </div>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        {!disabled ? (
          <button
            type="button"
            onClick={() => onChange([...value, { name: "", percent: "" }])}
            className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
          >
            <Plus className="size-3.5" /> Ajouter une taxe
          </button>
        ) : (
          <span />
        )}
        {value.length > 0 && (
          <span className="text-xs text-neutral-500">
            Total des taxes : {String(Math.round(total * 100) / 100).replace(".", ",")} % du HT
          </span>
        )}
      </div>
    </div>
  );
}
