"use client";

import { useEffect, useState } from "react";
import { Loader2, Plus, Download, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetTrigger, SheetContent, SheetClose } from "@/components/ui/sheet";
import { Tabs, TabsList, TabsTab, TabsIndicator, TabsPanel } from "@/components/ui/tabs";
import { inputClass, labelClass } from "@/components/admin/form-styles";
import { formatFcfa } from "@/lib/format-currency";
import { useAuth } from "@/lib/auth/auth-context";
import { profileRoles } from "@/lib/firebase/types";
import {
  listCashEntries, createCashEntry, reconcileCashEntry,
  downloadCashVoucherPdf, downloadMonthlyCashStatement,
  listBankEntries, createBankEntry, reconcileBankEntry, deleteBankEntry,
  listCapitalContributions, createCapitalContribution, validateCapitalContribution,
  submitCapitalContributionForLegalRegistration, postCapitalContributionJournalEntry,
  getCapitalLiquidity, type CapitalLiquidity,
  getCashBalance, type CashBalance,
} from "@/lib/api/treasury";
import type {
  BankEntry, BankEntrySource, CapitalContribution,
  CashEntry, CashEntrySource,
} from "@/lib/api/types";
import { useAutoRefresh } from "@/lib/admin/auto-refresh";

const CAN_MANAGE_CAISSE = ["SUPER_ADMIN", "COMPTABLE", "CAISSIER"];
const CAN_MANAGE_BANQUE_CAPITAL = ["SUPER_ADMIN", "COMPTABLE"];

export function Tresorerie() {
  return (
    <div>
      <div className="mb-6">
        <h1 className="text-2xl font-semibold text-neutral-900">Trésorerie</h1>
        <p className="text-sm text-neutral-500">
          Caisse physique, compte bancaire et apports en capital — chaque mouvement rapproché poste
          automatiquement son écriture comptable.
        </p>
      </div>

      <Tabs defaultValue="caisse">
        <TabsList>
          <TabsTab value="caisse">Caisse</TabsTab>
          <TabsTab value="banque">Banque</TabsTab>
          <TabsTab value="capital">Apports capital</TabsTab>
          <TabsIndicator />
        </TabsList>

        <TabsPanel value="caisse" className="pt-6">
          <CaissePanel />
        </TabsPanel>
        <TabsPanel value="banque" className="pt-6">
          <BanquePanel />
        </TabsPanel>
        <TabsPanel value="capital" className="pt-6">
          <CapitalPanel />
        </TabsPanel>
      </Tabs>
    </div>
  );
}

const CASH_SOURCE_LABELS: Record<CashEntrySource, string> = {
  CLIENT_ESPECES: "Client paie en espèces",
  RETRAIT_BANQUE: "Retrait compte bancaire",
  DEPOT_BANQUE: "Dépôt espèces → banque",
  DEPENSE_OPERATIONNELLE: "Dépense opérationnelle",
  FOURNISSEUR_ESPECES: "Paiement fournisseur en espèces",
  CONVERSION_APPORT_CAPITAL: "Conversion d'apport capital en liquidité de caisse",
  RETOUR_APPORT_CAPITAL: "Retour de la caisse vers l'apport capital",
};

function CaissePanel() {
  const { profile } = useAuth();
  const canManage = profileRoles(profile).some((r) => CAN_MANAGE_CAISSE.includes(r));
  const [entries, setEntries] = useState<CashEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [balance, setBalance] = useState<CashBalance | null>(null);

  // Le solde est relu juste après une pièce (encaissement / décaissement) ou un
  // rapprochement fait ici, et quand la trésorerie change ailleurs (autre
  // poste) — jamais pour une modification sans rapport.
  useAutoRefresh(() => load(), ["treasury"]);
  async function load() {
    try {
      const [res, bal] = await Promise.all([listCashEntries(), getCashBalance().catch(() => null)]);
      setEntries(res.results);
      if (bal) setBalance(bal);
    } catch {
      setError("Impossible de charger la caisse.");
    }
  }

  useEffect(() => { load(); }, []);

  async function handleReconcile(id: string) {
    setActingId(id);
    try {
      await reconcileCashEntry(id);
      await load();
    } finally {
      setActingId(null);
    }
  }

  async function handleExportStatement() {
    setExporting(true);
    try {
      const now = new Date();
      await downloadMonthlyCashStatement(now.getFullYear(), now.getMonth() + 1, profile ? `${profile.firstName} ${profile.lastName}` : undefined);
    } finally {
      setExporting(false);
    }
  }

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!entries) {
    return <div className="flex justify-center py-16"><Loader2 className="size-6 animate-spin text-neutral-400" /></div>;
  }

  return (
    <div>
      {balance && (
        <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-primary/30 bg-primary/5 p-4 shadow-sm sm:col-span-1">
            <p className="text-xs font-medium text-neutral-600">Solde en caisse</p>
            <p className={`mt-1 text-3xl font-semibold ${Number(balance.balance) < 0 ? "text-destructive" : "text-neutral-900"}`}>
              {formatFcfa(balance.balance)}
            </p>
            <p className="mt-1 text-[11px] text-neutral-500">
              {balance.last_movement_at
                ? `Dernier mouvement le ${new Date(balance.last_movement_at).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" })}`
                : "Aucun mouvement"}
              {balance.unreconciled > 0 && ` · ${balance.unreconciled} pièce${balance.unreconciled > 1 ? "s" : ""} à rapprocher`}
            </p>
          </div>
          <div className="rounded-xl border border-neutral-200 bg-white p-4 shadow-sm">
            <p className="text-xs text-neutral-500">Encaissé aujourd&apos;hui</p>
            <p className="mt-1 text-xl font-semibold text-emerald-600">{formatFcfa(balance.today_in)}</p>
            <p className="mt-1 text-[11px] text-neutral-400">Total des entrées : {formatFcfa(balance.total_in)}</p>
          </div>
          <div className="rounded-xl border border-neutral-200 bg-white p-4 shadow-sm">
            <p className="text-xs text-neutral-500">Décaissé aujourd&apos;hui</p>
            <p className="mt-1 text-xl font-semibold text-rose-600">{formatFcfa(balance.today_out)}</p>
            <p className="mt-1 text-[11px] text-neutral-400">Total des sorties : {formatFcfa(balance.total_out)}</p>
          </div>
        </div>
      )}
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
        <Button variant="outline" onClick={handleExportStatement} disabled={exporting} className="gap-1.5 rounded-full px-4">
          {exporting ? <Loader2 className="size-4 animate-spin" /> : <Download className="size-4" />}
          État de caisse (mois en cours)
        </Button>
        {canManage && (
          <Sheet open={open} onOpenChange={setOpen}>
            <SheetTrigger render={<Button className="gap-1.5 rounded-full px-4"><Plus className="size-4" /> Nouvelle pièce</Button>} />
            <SheetContent title="Nouvelle pièce de caisse">
              <CashEntryForm onSaved={() => { setOpen(false); load(); }} />
            </SheetContent>
          </Sheet>
        )}
      </div>

      <div className="overflow-x-auto rounded-xl border border-neutral-200 shadow-sm">
        <table className="table-responsive w-full text-sm">
          <thead className="bg-neutral-50 text-left text-xs text-neutral-500 uppercase">
            <tr>
              <th className="px-4 py-3 font-medium">N° pièce</th>
              <th className="px-4 py-3 font-medium">Motif</th>
              <th className="px-4 py-3 font-medium">Montant</th>
              <th className="px-4 py-3 font-medium">Date</th>
              <th className="px-4 py-3 font-medium">Statut</th>
              {canManage && <th className="px-4 py-3 font-medium">Action</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {entries.map((entry) => (
              <tr key={entry.id}>
                <td className="px-4 py-3 font-mono text-xs text-neutral-500" data-label="N° pièce">{entry.voucher_number}</td>
                <td className="px-4 py-3 text-neutral-700" data-label="Motif">{CASH_SOURCE_LABELS[entry.source]}</td>
                <td className="px-4 py-3 text-neutral-900" data-label="Montant">
                  <span className={entry.type === "ENTREE" ? "text-emerald-700" : "text-neutral-900"}>
                    {entry.type === "ENTREE" ? "+" : "−"}{formatFcfa(entry.amount)}
                  </span>
                </td>
                <td className="px-4 py-3 text-neutral-500" data-label="Date">{entry.date}</td>
                <td className="px-4 py-3" data-label="Statut">
                  {entry.reconciled_at ? (
                    <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-700">Rapprochée</span>
                  ) : (
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-700">En attente</span>
                  )}
                </td>
                {canManage && (
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2">
                      {!entry.reconciled_at && (
                        <button
                          disabled={actingId === entry.id}
                          onClick={() => handleReconcile(entry.id)}
                          className="rounded-full bg-primary/10 px-3 py-1 text-xs text-primary disabled:opacity-40"
                        >
                          Rapprocher
                        </button>
                      )}
                      <button
                        onClick={() => downloadCashVoucherPdf(entry)}
                        className="rounded-full border border-neutral-200 px-3 py-1 text-xs text-neutral-600 hover:border-neutral-300"
                      >
                        PDF
                      </button>
                    </div>
                  </td>
                )}
              </tr>
            ))}
            {entries.length === 0 && (
              <tr><td colSpan={canManage ? 6 : 5} className="px-4 py-8 text-center text-neutral-400">Aucun mouvement de caisse.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CashEntryForm({ onSaved }: { onSaved: () => void }) {
  const [type, setType] = useState<CashEntry["type"]>("ENTREE");
  const [source, setSource] = useState<CashEntrySource>("CLIENT_ESPECES");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const sourcesForType: CashEntrySource[] =
    type === "ENTREE"
      ? ["CLIENT_ESPECES", "RETRAIT_BANQUE", "CONVERSION_APPORT_CAPITAL"]
      : ["DEPOT_BANQUE", "DEPENSE_OPERATIONNELLE", "FOURNISSEUR_ESPECES", "RETOUR_APPORT_CAPITAL"];
  const isCapitalMove = source === "CONVERSION_APPORT_CAPITAL" || source === "RETOUR_APPORT_CAPITAL";
  const [capital, setCapital] = useState<CapitalLiquidity | null>(null);
  useEffect(() => {
    if (isCapitalMove) getCapitalLiquidity().then(setCapital).catch(() => setCapital(null));
  }, [isCapitalMove]);
  const capitalLimit = capital
    ? source === "CONVERSION_APPORT_CAPITAL"
      ? Number(capital.available)
      : Math.max(0, Math.min(Number(capital.in_cash), Number(capital.cash_balance)))
    : null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await createCashEntry({ type, source, amount, date, description });
      onSaved();
    } catch (err) {
      const body = (err as { body?: Record<string, unknown> })?.body;
      const first = body && Object.values(body)[0];
      setError(Array.isArray(first) && typeof first[0] === "string" ? first[0] : "Impossible de créer la pièce de caisse.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">{error}</p>}
      <label className="block">
        <span className={labelClass}>Type</span>
        <select value={type} onChange={(e) => { setType(e.target.value as CashEntry["type"]); setSource(e.target.value === "ENTREE" ? "CLIENT_ESPECES" : "DEPOT_BANQUE"); }} className={inputClass}>
          <option value="ENTREE">Entrée</option>
          <option value="SORTIE">Sortie</option>
        </select>
      </label>
      <label className="block">
        <span className={labelClass}>Motif</span>
        <select value={source} onChange={(e) => setSource(e.target.value as CashEntrySource)} className={inputClass}>
          {sourcesForType.map((s) => <option key={s} value={s}>{CASH_SOURCE_LABELS[s]}</option>)}
        </select>
      </label>
      {isCapitalMove && (
        <div className="rounded-lg border border-sky-200 bg-sky-50 px-3.5 py-2.5 text-xs text-sky-900">
          {source === "CONVERSION_APPORT_CAPITAL"
            ? "Les fonds de l'apport capital passent en caisse pour régler les charges en espèces. Le capital social n'est pas modifié."
            : "Les espèces non utilisées retournent vers l'apport capital, qui redevient disponible."}
          {capital && (
            <span className="mt-1.5 block font-semibold">
              {source === "CONVERSION_APPORT_CAPITAL"
                ? `Apport disponible à convertir : ${Math.round(Number(capital.available)).toLocaleString("fr-FR")} FCFA`
                : `Retour possible : ${Math.round(capitalLimit ?? 0).toLocaleString("fr-FR")} FCFA (converti encore en caisse : ${Math.round(Number(capital.in_cash)).toLocaleString("fr-FR")} FCFA)`}
              {" · "}Capital apporté : {Math.round(Number(capital.capital_contributed)).toLocaleString("fr-FR")} FCFA
            </span>
          )}
        </div>
      )}
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className={labelClass}>Montant (FCFA)</span>
          <input type="number" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className={inputClass} required />
        </label>
        <label className="block">
          <span className={labelClass}>Date</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} className={inputClass} required />
        </label>
      </div>
      <label className="block">
        <span className={labelClass}>Description</span>
        <textarea value={description} onChange={(e) => setDescription(e.target.value)} className={`${inputClass} min-h-20`} />
      </label>
      <div className="flex items-center justify-between pt-2">
        <SheetClose render={<Button type="button" variant="outline" className="rounded-full px-4">Annuler</Button>} />
        <Button type="submit" disabled={saving} className="rounded-full px-5">
          {saving ? <Loader2 className="size-4 animate-spin" /> : "Créer"}
        </Button>
      </div>
    </form>
  );
}

const BANK_SOURCE_LABELS: Record<BankEntrySource, string> = {
  APPORT_CAPITAL: "Apport capital",
  CLIENT_CHEQUE: "Client paie chèque",
  CLIENT_VIREMENT: "Client paie virement",
  CAISSE_DEPOT: "Dépôt espèces caisse",
  FOURNISSEUR_CHEQUE: "Paiement fournisseur chèque",
  FOURNISSEUR_VIREMENT: "Paiement fournisseur virement",
  RETRAIT_ESPECES: "Retrait espèces",
  AUTRE: "Autre",
};

function BanquePanel() {
  const { profile } = useAuth();
  const canManage = profileRoles(profile).some((r) => CAN_MANAGE_BANQUE_CAPITAL.includes(r));
  const isSuperAdmin = profileRoles(profile).includes("SUPER_ADMIN");
  const [entries, setEntries] = useState<BankEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);

  useAutoRefresh(() => load());
  async function load() {
    try {
      const res = await listBankEntries();
      setEntries(res.results);
    } catch {
      setError("Impossible de charger les mouvements bancaires.");
    }
  }

  useEffect(() => { load(); }, []);

  async function handleReconcile(id: string) {
    setActingId(id);
    try {
      await reconcileBankEntry(id);
      await load();
    } finally {
      setActingId(null);
    }
  }

  /** Triple confirmation : deux validations puis la saisie de SUPPRIMER. */
  async function handleDelete(entry: BankEntry) {
    const label = `${entry.reference} — ${entry.type === "ENTREE" ? "+" : "−"}${formatFcfa(entry.amount)} du ${entry.date}`;
    if (!window.confirm(`Supprimer le mouvement bancaire ${label} ?`)) return;
    const warning = entry.reconciled_at
      ? "Ce mouvement est RAPPROCHÉ : son écriture de banque restera au Grand Livre et devra être contrepassée à la main.

"
      : "";
    if (!window.confirm(`${warning}Deuxième confirmation : la suppression est définitive (une trace reste dans le journal d'audit). Continuer ?`)) return;
    const typed = window.prompt("Dernière confirmation : saisissez SUPPRIMER pour supprimer définitivement ce mouvement.");
    if (typed?.trim() !== "SUPPRIMER") {
      if (typed !== null) window.alert("Saisie incorrecte : rien n'a été supprimé.");
      return;
    }
    setActingId(entry.id);
    try {
      const res = await deleteBankEntry(entry.id);
      if (res?.detail) window.alert(res.detail);
      await load();
    } catch (err) {
      window.alert(err instanceof Error ? err.message : "Suppression impossible.");
    } finally {
      setActingId(null);
    }
  }

  if (!canManage) {
    return <p className="text-sm text-neutral-400">Réservé au Comptable / Super-Admin.</p>;
  }
  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!entries) {
    return <div className="flex justify-center py-16"><Loader2 className="size-6 animate-spin text-neutral-400" /></div>;
  }

  return (
    <div>
      <div className="mb-4 flex items-center justify-end">
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetTrigger render={<Button className="gap-1.5 rounded-full px-4"><Plus className="size-4" /> Nouveau mouvement</Button>} />
          <SheetContent title="Nouveau mouvement bancaire">
            <BankEntryForm onSaved={() => { setOpen(false); load(); }} />
          </SheetContent>
        </Sheet>
      </div>

      <div className="overflow-x-auto rounded-xl border border-neutral-200 shadow-sm">
        <table className="table-responsive w-full text-sm">
          <thead className="bg-neutral-50 text-left text-xs text-neutral-500 uppercase">
            <tr>
              <th className="px-4 py-3 font-medium">Référence</th>
              <th className="px-4 py-3 font-medium">Motif</th>
              <th className="px-4 py-3 font-medium">Montant</th>
              <th className="px-4 py-3 font-medium">Date</th>
              <th className="px-4 py-3 font-medium">Statut</th>
              <th className="px-4 py-3 font-medium">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {entries.map((entry) => (
              <tr key={entry.id}>
                <td className="px-4 py-3 font-mono text-xs text-neutral-500" data-label="Référence">{entry.reference}</td>
                <td className="px-4 py-3 text-neutral-700" data-label="Motif">{BANK_SOURCE_LABELS[entry.source]}</td>
                <td className="px-4 py-3" data-label="Montant">
                  <span className={entry.type === "ENTREE" ? "text-emerald-700" : "text-neutral-900"}>
                    {entry.type === "ENTREE" ? "+" : "−"}{formatFcfa(entry.amount)}
                  </span>
                </td>
                <td className="px-4 py-3 text-neutral-500" data-label="Date">{entry.date}</td>
                <td className="px-4 py-3" data-label="Statut">
                  {entry.reconciled_at ? (
                    <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-700">Rapproché</span>
                  ) : (
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-700">En attente</span>
                  )}
                </td>
                <td className="px-4 py-3" data-label="Action">
                  <div className="flex flex-wrap items-center gap-2">
                    {!entry.reconciled_at && (
                      <button
                        disabled={actingId === entry.id}
                        onClick={() => handleReconcile(entry.id)}
                        className="rounded-full bg-primary/10 px-3 py-1 text-xs text-primary disabled:opacity-40"
                      >
                        Rapprocher
                      </button>
                    )}
                    {isSuperAdmin && (
                      <button
                        type="button"
                        disabled={actingId === entry.id}
                        onClick={() => handleDelete(entry)}
                        aria-label={`Supprimer le mouvement ${entry.reference}`}
                        title="Supprimer (Super-Admin)"
                        className="rounded-full p-1.5 text-neutral-400 hover:bg-red-50 hover:text-red-600 disabled:opacity-40"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
            {entries.length === 0 && (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-neutral-400">Aucun mouvement bancaire.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function BankEntryForm({ onSaved }: { onSaved: () => void }) {
  const [type, setType] = useState<BankEntry["type"]>("ENTREE");
  const [source, setSource] = useState<BankEntrySource>("CLIENT_VIREMENT");
  const [amount, setAmount] = useState("");
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [reference, setReference] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const sourcesForType: BankEntrySource[] =
    type === "ENTREE"
      ? ["APPORT_CAPITAL", "CLIENT_CHEQUE", "CLIENT_VIREMENT", "CAISSE_DEPOT", "AUTRE"]
      : ["FOURNISSEUR_CHEQUE", "FOURNISSEUR_VIREMENT", "RETRAIT_ESPECES", "AUTRE"];

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await createBankEntry({ type, source, amount, date, reference, description });
      onSaved();
    } catch {
      setError("Impossible de créer le mouvement bancaire.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">{error}</p>}
      <label className="block">
        <span className={labelClass}>Type</span>
        <select value={type} onChange={(e) => { setType(e.target.value as BankEntry["type"]); setSource(e.target.value === "ENTREE" ? "CLIENT_VIREMENT" : "FOURNISSEUR_VIREMENT"); }} className={inputClass}>
          <option value="ENTREE">Crédit</option>
          <option value="SORTIE">Débit</option>
        </select>
      </label>
      <label className="block">
        <span className={labelClass}>Motif</span>
        <select value={source} onChange={(e) => setSource(e.target.value as BankEntrySource)} className={inputClass}>
          {sourcesForType.map((s) => <option key={s} value={s}>{BANK_SOURCE_LABELS[s]}</option>)}
        </select>
      </label>
      <div className="grid grid-cols-2 gap-3">
        <label className="block">
          <span className={labelClass}>Montant (FCFA)</span>
          <input type="number" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className={inputClass} required />
        </label>
        <label className="block">
          <span className={labelClass}>Date</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} className={inputClass} required />
        </label>
      </div>
      <label className="block">
        <span className={labelClass}>N° chèque / virement</span>
        <input value={reference} onChange={(e) => setReference(e.target.value)} className={inputClass} required />
      </label>
      <label className="block">
        <span className={labelClass}>Description</span>
        <textarea value={description} onChange={(e) => setDescription(e.target.value)} className={`${inputClass} min-h-20`} />
      </label>
      <div className="flex items-center justify-between pt-2">
        <SheetClose render={<Button type="button" variant="outline" className="rounded-full px-4">Annuler</Button>} />
        <Button type="submit" disabled={saving} className="rounded-full px-5">
          {saving ? <Loader2 className="size-4 animate-spin" /> : "Créer"}
        </Button>
      </div>
    </form>
  );
}

const CAPITAL_STATUS_LABELS: Record<CapitalContribution["status"], string> = {
  BROUILLON: "Brouillon",
  DOCUMENTS_TRANSMIS: "Documents transmis",
  VALIDEE: "Validée (Finance)",
  ENREGISTREE: "Enregistrée légalement",
  COMPTABILISEE: "Comptabilisée",
};

const CAPITAL_STATUS_COLORS: Record<CapitalContribution["status"], string> = {
  BROUILLON: "bg-neutral-100 text-neutral-600",
  DOCUMENTS_TRANSMIS: "bg-amber-100 text-amber-700",
  VALIDEE: "bg-primary/10 text-primary",
  ENREGISTREE: "bg-primary/10 text-primary",
  COMPTABILISEE: "bg-emerald-100 text-emerald-700",
};

function CapitalPanel() {
  const { profile } = useAuth();
  const canManage = profileRoles(profile).some((r) => CAN_MANAGE_BANQUE_CAPITAL.includes(r));
  const [contributions, setContributions] = useState<CapitalContribution[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [actingId, setActingId] = useState<string | null>(null);

  useAutoRefresh(() => load());
  async function load() {
    try {
      const res = await listCapitalContributions();
      setContributions(res.results);
    } catch {
      setError("Impossible de charger les apports en capital.");
    }
  }

  useEffect(() => { load(); }, []);

  async function handleAction(id: string, action: (id: string) => Promise<unknown>) {
    setActingId(id);
    try {
      await action(id);
      await load();
    } finally {
      setActingId(null);
    }
  }

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!contributions) {
    return <div className="flex justify-center py-16"><Loader2 className="size-6 animate-spin text-neutral-400" /></div>;
  }

  return (
    <div>
      <div className="mb-4 flex items-center justify-end">
        <Sheet open={open} onOpenChange={setOpen}>
          <SheetTrigger render={<Button className="gap-1.5 rounded-full px-4"><Plus className="size-4" /> Nouvel apport</Button>} />
          <SheetContent title="Nouvel apport en capital">
            <CapitalContributionForm onSaved={() => { setOpen(false); load(); }} />
          </SheetContent>
        </Sheet>
      </div>

      <div className="overflow-x-auto rounded-xl border border-neutral-200 shadow-sm">
        <table className="table-responsive w-full text-sm">
          <thead className="bg-neutral-50 text-left text-xs text-neutral-500 uppercase">
            <tr>
              <th className="px-4 py-3 font-medium">Montant</th>
              <th className="px-4 py-3 font-medium">Date prévue</th>
              <th className="px-4 py-3 font-medium">Statut</th>
              {canManage && <th className="px-4 py-3 font-medium">Action</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {contributions.map((c) => (
              <tr key={c.id}>
                <td className="px-4 py-3 font-mono text-neutral-900" data-label="Montant">{formatFcfa(c.amount)}</td>
                <td className="px-4 py-3 text-neutral-500" data-label="Date prévue">{c.contribution_date}</td>
                <td className="px-4 py-3" data-label="Statut">
                  <span className={`rounded-full px-2 py-0.5 text-xs ${CAPITAL_STATUS_COLORS[c.status]}`}>
                    {CAPITAL_STATUS_LABELS[c.status]}
                  </span>
                </td>
                {canManage && (
                  <td className="px-4 py-3" data-label="Action">
                    {c.status === "BROUILLON" && (
                      <button disabled={actingId === c.id} onClick={() => handleAction(c.id, validateCapitalContribution)} className="rounded-full bg-primary/10 px-3 py-1 text-xs text-primary disabled:opacity-40">
                        Valider justificatifs
                      </button>
                    )}
                    {c.status === "VALIDEE" && (
                      <button disabled={actingId === c.id} onClick={() => handleAction(c.id, submitCapitalContributionForLegalRegistration)} className="rounded-full bg-primary/10 px-3 py-1 text-xs text-primary disabled:opacity-40">
                        Enregistrer légalement
                      </button>
                    )}
                    {c.status === "ENREGISTREE" && (
                      <button disabled={actingId === c.id} onClick={() => handleAction(c.id, postCapitalContributionJournalEntry)} className="rounded-full bg-emerald-100 px-3 py-1 text-xs text-emerald-700 disabled:opacity-40">
                        Comptabiliser
                      </button>
                    )}
                  </td>
                )}
              </tr>
            ))}
            {contributions.length === 0 && (
              <tr><td colSpan={canManage ? 4 : 3} className="px-4 py-8 text-center text-neutral-400">Aucun apport en capital.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CapitalContributionForm({ onSaved }: { onSaved: () => void }) {
  const [amount, setAmount] = useState("");
  const [contributionDate, setContributionDate] = useState(new Date().toISOString().slice(0, 10));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await createCapitalContribution({ amount, contribution_date: contributionDate });
      onSaved();
    } catch {
      setError("Impossible de créer l'apport en capital.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {error && <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">{error}</p>}
      <label className="block">
        <span className={labelClass}>Montant (FCFA)</span>
        <input type="number" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className={inputClass} required />
      </label>
      <label className="block">
        <span className={labelClass}>Date prévue de l&apos;apport</span>
        <input type="date" value={contributionDate} onChange={(e) => setContributionDate(e.target.value)} className={inputClass} required />
      </label>
      <p className="text-xs text-neutral-400">
        Procès-verbal AGE, attestation de dépôt, statuts mis à jour et annonce légale à transmettre au Directeur
        Financier avant validation.
      </p>
      <div className="flex items-center justify-between pt-2">
        <SheetClose render={<Button type="button" variant="outline" className="rounded-full px-4">Annuler</Button>} />
        <Button type="submit" disabled={saving} className="rounded-full px-5">
          {saving ? <Loader2 className="size-4 animate-spin" /> : "Créer"}
        </Button>
      </div>
    </form>
  );
}
