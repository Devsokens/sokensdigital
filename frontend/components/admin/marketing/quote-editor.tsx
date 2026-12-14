"use client";

import { listOffers, type ServiceOffer } from "@/lib/api/services";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, ChevronRight, Loader2, Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { inputClass, labelClass } from "@/components/admin/form-styles";
import { formatFcfa } from "@/lib/format-currency";
import {
  createQuote,
  updateQuote,
  getQuoteSettings,
  type QuoteInput,
  type QuoteLineInput,
} from "@/lib/api/marketing";
import type { Quote, QuoteSettings, QuotePaymentTerm, Lead } from "@/lib/api/types";
import { QuoteDocumentPages, QUOTE_PAGE_COUNT, quoteBreakdown, quoteTaxes, type QuoteDocumentData } from "@/components/admin/marketing/quote-document-pages";
import { DocumentPreviewCards } from "@/components/admin/marketing/document-preview-cards";
import { DOCUMENT_COLOR_SWATCHES } from "@/components/admin/marketing/document-print-primitives";
import { ClientLeadSelector, type SelectedClientEntity } from "@/components/admin/marketing/client-lead-selector";
import { SendDocumentModal } from "@/components/admin/marketing/send-document-modal";
import { sendQuote } from "@/lib/api/marketing";
import { Send } from "lucide-react";
import { cn } from "@/lib/utils";

const EMPTY_LINE: QuoteLineInput = { service_title: "", description: "", quantity: "1", unit_price: "0", amount_label: "" };
const EMPTY_TERM: QuotePaymentTerm = { label: "", percentage: 0 };

const STEPS = ["Informations", "Prestations", "Conditions"];

function linesFromQuote(quote?: Quote): QuoteLineInput[] {
  if (!quote || quote.lines.length === 0) return [{ ...EMPTY_LINE }];
  return quote.lines.map((l) => ({
    service_title: l.service_title,
    description: l.description,
    quantity: l.quantity,
    unit_price: l.unit_price,
    amount_label: l.amount_label,
  }));
}

export function QuoteEditor({ quote, basePath = "/admin/marketing/devis" }: { quote?: Quote; basePath?: string }) {
  const router = useRouter();
  const [clientName, setClientName] = useState(quote?.client_name ?? "");
  const [subject, setSubject] = useState(quote?.subject ?? "");
  const [introMessage, setIntroMessage] = useState(quote?.intro_message ?? "");
  const [description, setDescription] = useState(quote?.description ?? "");
  const [projectDuration, setProjectDuration] = useState(quote?.project_duration ?? "");
  const [expiryDate, setExpiryDate] = useState(quote?.expiry_date ?? "");
  const [discount, setDiscount] = useState(quote?.discount_amount ?? "0");
  const [documentColor, setDocumentColor] = useState(quote?.document_color ?? DOCUMENT_COLOR_SWATCHES[0]);
  // Client soumis à la retenue de TPS ; ancien régime pour les devis déjà envoyés avant le changement.
  const [tpsSubject, setTpsSubject] = useState(quote?.tps_subject ?? true);
  const tpsRetenue = quote?.tps_retenue ?? true;
  const [lines, setLines] = useState<QuoteLineInput[]>(linesFromQuote(quote));
  const [terms, setTerms] = useState<QuotePaymentTerm[]>(quote?.payment_terms ?? []);
  const [settings, setSettings] = useState<QuoteSettings | null>(null);
  // Catalogue des offres (grille tarifaire) — vide si l'utilisateur n'a accès à aucun pôle.
  const [catalogue, setCatalogue] = useState<ServiceOffer[]>([]);
  useEffect(() => {
    listOffers(undefined, true).then((r) => setCatalogue(r.results)).catch(() => setCatalogue([]));
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [selectedEntity, setSelectedEntity] = useState<SelectedClientEntity | null>(null);
  const [sendOpen, setSendOpen] = useState(false);
  const [savedQuoteForSend, setSavedQuoteForSend] = useState<Quote | null>(null);
  const [step, setStep] = useState(0);

  useEffect(() => {
    getQuoteSettings()
      .then((s) => {
        setSettings(s);
        if (!quote) setTerms((prev) => (prev.length > 0 ? prev : s.default_payment_terms));
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function updateLine(index: number, patch: Partial<QuoteLineInput>) {
    setLines((prev) => prev.map((l, i) => (i === index ? { ...l, ...patch } : l)));
  }

  function addLine() {
    setLines((prev) => [...prev, { ...EMPTY_LINE }]);
  }

  function removeLine(index: number) {
    setLines((prev) => prev.filter((_, i) => i !== index));
  }

  function updateTerm(index: number, patch: Partial<QuotePaymentTerm>) {
    setTerms((prev) => prev.map((t, i) => (i === index ? { ...t, ...patch } : t)));
  }

  function addTerm() {
    setTerms((prev) => [...prev, { ...EMPTY_TERM }]);
  }

  function removeTerm(index: number) {
    setTerms((prev) => prev.filter((_, i) => i !== index));
  }

  const estimatedHt = lines.reduce(
    (sum, l) => sum + (Number(l.quantity) || 0) * (Number(l.unit_price) || 0),
    0
  ) - (Number(discount) || 0);
  // Taxes du devis (figées à sa création), sinon la liste des paramètres.
  const taxes = quoteTaxes(quote, settings);
  const taxRate = taxes.reduce((sum, t) => sum + t.rate, 0);
  const estimatedTtc = estimatedHt * (1 + taxRate);
  const breakdown = quoteBreakdown(estimatedHt, taxes, { tps_retenue: tpsRetenue, tps_subject: tpsSubject });
  const pctLabel = (rate: number) => String(Math.round(rate * 10000) / 100).replace(".", ",");

  // Détail du montant à payer (TPS retenue à la source), comme le document.
  const totalsSummary = (
    <div className="rounded-lg bg-neutral-50 px-3.5 py-2.5 text-sm text-neutral-700">
      {breakdown.retenue ? (
        <>
          <div>Prestation (MHT) : <span className="font-medium text-neutral-900">{formatFcfa(estimatedHt)}</span></div>
          {breakdown.added.map((t) => (
            <div key={t.name}>
              {t.name} {pctLabel(t.rate)} % : <span className="font-medium text-neutral-900">{formatFcfa(estimatedHt * t.rate)}</span>
            </div>
          ))}
          <div>MTTC : <span className="font-medium text-neutral-900">{formatFcfa(breakdown.mttc)}</span></div>
          {breakdown.tps > 0 && (
            <div>
              TPS {pctLabel(breakdown.tpsRate)} % : <span className="font-medium text-neutral-900">− {formatFcfa(breakdown.tps)}</span>
              <span className="block text-xs text-neutral-600">retenue, déclarée et reversée aux impôts par le client</span>
            </div>
          )}
          <div>Net à payer : <span className="font-semibold text-neutral-900">{formatFcfa(breakdown.net)}</span></div>
          <label className="mt-2 flex items-start gap-2 text-neutral-800">
            <input type="checkbox" checked={tpsSubject} onChange={(e) => setTpsSubject(e.target.checked)} className="mt-0.5" />
            <span>Client soumis à la TPS (retenue à la source sur le MTTC)</span>
          </label>
        </>
      ) : (
        <>
          <div>Total HT : <span className="font-medium text-neutral-900">{formatFcfa(estimatedHt)}</span></div>
          {taxes.map((t) => (
            <div key={t.name}>
              {t.name} {pctLabel(t.rate)} % : <span className="font-medium text-neutral-900">{formatFcfa(estimatedHt * t.rate)}</span>
            </div>
          ))}
          <div>Montant du devis (TTC) : <span className="font-semibold text-neutral-900">{formatFcfa(estimatedTtc)}</span></div>
        </>
      )}
    </div>
  );

  // Prix de la grille = TTC ; les lignes du devis sont en HT.
  function addCatalogueOffer(offerId: string) {
    const offer = catalogue.find((o) => o.id === offerId);
    if (!offer) return;
    // Prix de la grille = MTTC (TPS retenue à part) : HT = MTTC / (1 + CSS…).
    const ht = Number(offer.price_ttc) / (1 + breakdown.added.reduce((sum, t) => sum + t.rate, 0));
    const period = offer.kind === "MENSUEL" ? " (abonnement mensuel, réglé en une fois chaque mois)" : offer.kind === "ANNUEL" ? " (abonnement annuel)" : "";
    const line = { ...EMPTY_LINE, service_title: offer.name + period, description: offer.features, unit_price: ht.toFixed(2) };
    setLines((prev) => (prev.length === 1 && !prev[0].service_title.trim() ? [line] : [...prev, line]));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);

    const payload: QuoteInput = {
      client_name: clientName,
      subject,
      intro_message: introMessage,
      description,
      project_duration: projectDuration,
      payment_terms: terms.filter((t) => t.label.trim()),
      expiry_date: expiryDate || undefined,
      discount_amount: discount,
      document_color: documentColor,
      tps_subject: tpsSubject,
      lines: lines.filter((l) => l.service_title.trim()),
    };

    if (payload.lines.length === 0) {
      setError("Ajoute au moins une ligne de prestation.");
      return;
    }

    setSaving(true);
    try {
      const saved = quote ? await updateQuote(quote.id, payload) : await createQuote(payload);
      const action = (window as unknown as { __quoteAction?: string }).__quoteAction;
      if (action === "saveAndSend") {
        setSavedQuoteForSend(saved);
        setSendOpen(true);
      } else {
        router.push(`${basePath}?saved=${saved.id}`);
      }
    } catch {
      setError(quote ? "Impossible de modifier ce devis." : "Impossible de créer le devis.");
    } finally {
      setSaving(false);
    }
  }

  const draftDocument: QuoteDocumentData = {
    quote_number: quote?.quote_number ?? "BROUILLON",
    client_name: clientName,
    intro_message: introMessage,
    subject,
    description,
    project_duration: projectDuration,
    issue_date: quote?.issue_date ?? "",
    discount_amount: discount,
    vat_rate: quote?.vat_rate,
    css_rate: quote?.css_rate,
    extra_taxes: quote?.extra_taxes,
    tps_retenue: tpsRetenue,
    tps_subject: tpsSubject,
    payment_terms: terms.length > 0 ? terms : settings?.default_payment_terms ?? [],
    lines: lines.map((l, i) => ({
      id: String(i),
      service_title: l.service_title,
      description: l.description ?? "",
      total_line: String((Number(l.quantity) || 0) * (Number(l.unit_price) || 0)),
      amount_label: l.amount_label ?? "",
    })),
  };

  return (
    <div>
      <Link
        href={basePath}
        className="mb-5 inline-flex items-center gap-1.5 text-xs font-semibold text-neutral-500 hover:text-neutral-800"
      >
        <ArrowLeft className="size-3.5" /> Devis
      </Link>

      <h1 className="mb-6 text-2xl font-semibold text-neutral-900">
        {quote ? `Modifier ${quote.quote_number}` : "Nouveau devis"}
      </h1>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_auto]">
        <form onSubmit={handleSubmit} className="space-y-5">
          {error && (
            <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">
              {error}
            </p>
          )}

          {/* Sur téléphone, seul le libellé de l'étape en cours s'affiche. */}
          <div className="flex items-center gap-1.5">
            {STEPS.map((label, i) => (
              <div key={label} className="flex min-w-0 items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setStep(i)}
                  aria-label={label}
                  className={cn(
                    "flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold transition-colors",
                    step === i ? "bg-primary text-primary-foreground" : "bg-neutral-100 text-neutral-500 hover:bg-neutral-200"
                  )}
                >
                  <span className="flex size-4 items-center justify-center rounded-full bg-white/25 text-[0.65rem]">{i + 1}</span>
                  <span className={cn("truncate", step !== i && "hidden sm:inline")}>{label}</span>
                </button>
                {i < STEPS.length - 1 && <ChevronRight className="size-3.5 text-neutral-300" />}
              </div>
            ))}
          </div>

          {step === 0 && (
            <div className="space-y-5">
              <div className="grid items-start gap-3 sm:grid-cols-2">
                <ClientLeadSelector
                  value={clientName}
                  onChange={setClientName}
                  onEntityChange={setSelectedEntity}
                />
                <label className="block">
                  <span className={labelClass}>Date d&apos;expiration</span>
                  <input type="date" value={expiryDate ?? ""} onChange={(e) => setExpiryDate(e.target.value)} className={inputClass} />
                </label>
              </div>

              <label className="block">
                <span className={labelClass}>Objet</span>
                <input
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  placeholder="Création de l'application web pour ..."
                  className={inputClass}
                />
              </label>

              <label className="block">
                <span className={labelClass}>Durée du projet</span>
                <input
                  value={projectDuration}
                  onChange={(e) => setProjectDuration(e.target.value)}
                  placeholder="2 mois"
                  className={inputClass}
                />
              </label>

              <label className="block">
                <span className={labelClass}>Message d&apos;introduction (page de garde)</span>
                <textarea value={introMessage} onChange={(e) => setIntroMessage(e.target.value)} rows={4} className={inputClass} />
              </label>

              <label className="block">
                <span className={labelClass}>Description du projet</span>
                <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} className={inputClass} />
              </label>
            </div>
          )}

          {step === 1 && (
            <div className="space-y-5">
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <span className={labelClass}>Lignes de prestation</span>
                  <span className="flex items-center gap-3">
                    {catalogue.length > 0 && (
                      <select
                        value=""
                        onChange={(e) => addCatalogueOffer(e.target.value)}
                        className="rounded-lg border border-neutral-200 bg-white px-2 py-1 text-xs text-neutral-700"
                        aria-label="Ajouter une offre du catalogue"
                      >
                        <option value="">+ Offre du catalogue…</option>
                        {catalogue.map((o) => (
                          <option key={o.id} value={o.id}>{o.name} — {Math.round(Number(o.price_ttc)).toLocaleString("fr-FR")} F TTC</option>
                        ))}
                      </select>
                    )}
                    <button type="button" onClick={addLine} className="flex items-center gap-1 text-xs text-primary hover:underline">
                      <Plus className="size-3.5" /> Ajouter une ligne
                    </button>
                  </span>
                </div>
                <div className="space-y-3">
                  {lines.map((line, i) => {
                    const lineTotal = (Number(line.quantity) || 0) * (Number(line.unit_price) || 0);
                    return (
                      // Téléphone : grille 2 colonnes (textes en pleine largeur, Qté et
                      // prix côte à côte) ; grand écran : tout sur une ou deux lignes.
                      <div key={i} className="grid grid-cols-2 gap-2 rounded-lg border border-neutral-200 p-2.5 lg:flex lg:flex-wrap lg:items-center">
                        <input
                          value={line.service_title}
                          onChange={(e) => updateLine(i, { service_title: e.target.value })}
                          placeholder="Prestation"
                          aria-label="Prestation"
                          className={cn(inputClass, "col-span-2 lg:min-w-[160px] lg:flex-[2]")}
                        />
                        <input
                          value={line.description}
                          onChange={(e) => updateLine(i, { description: e.target.value })}
                          placeholder="Description"
                          aria-label="Description"
                          className={cn(inputClass, "col-span-2 lg:min-w-[160px] lg:flex-[2]")}
                        />
                        <input
                          type="number"
                          inputMode="decimal"
                          value={line.quantity}
                          onChange={(e) => updateLine(i, { quantity: e.target.value })}
                          placeholder="Qté"
                          aria-label="Quantité"
                          className={cn(inputClass, "lg:w-20 lg:shrink-0")}
                        />
                        <input
                          type="number"
                          inputMode="decimal"
                          value={line.unit_price}
                          onChange={(e) => updateLine(i, { unit_price: e.target.value })}
                          placeholder="Prix unitaire"
                          aria-label="Prix unitaire"
                          className={cn(inputClass, "lg:w-32 lg:shrink-0")}
                        />
                        <input
                          value={line.amount_label}
                          onChange={(e) => updateLine(i, { amount_label: e.target.value })}
                          placeholder="Montant affiché (ex. Offert)"
                          aria-label="Montant affiché"
                          className={cn(inputClass, "col-span-2 lg:min-w-[160px] lg:flex-1")}
                        />
                        <div className="col-span-2 flex items-center justify-between gap-3 lg:contents">
                          <span className="text-xs text-neutral-500 lg:w-28 lg:shrink-0 lg:text-right">
                            <span className="lg:hidden">Total de la ligne : </span>
                            {formatFcfa(lineTotal)}
                          </span>
                          <button
                            type="button"
                            onClick={() => removeLine(i)}
                            disabled={lines.length === 1}
                            aria-label="Retirer la ligne"
                            className="flex size-9 shrink-0 items-center justify-center rounded-lg text-neutral-400 hover:bg-destructive/5 hover:text-destructive disabled:opacity-30 lg:size-auto lg:hover:bg-transparent"
                          >
                            <Trash2 className="size-4" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              <label className="block">
                <span className={labelClass}>Remise (montant)</span>
                <input type="number" value={discount} onChange={(e) => setDiscount(e.target.value)} className={inputClass} />
              </label>

              {totalsSummary}
            </div>
          )}

          {step === 2 && (
            <div className="space-y-5">
              <div>
                <div className="mb-2 flex items-center justify-between">
                  <span className={labelClass}>Conditions de paiement</span>
                  <button type="button" onClick={addTerm} className="flex items-center gap-1 text-xs text-primary hover:underline">
                    <Plus className="size-3.5" /> Ajouter une échéance
                  </button>
                </div>
                <div className="space-y-2">
                  {terms.map((term, i) => (
                    <div key={i} className="grid grid-cols-12 items-end gap-2">
                      <label className="col-span-8 block">
                        <span className={labelClass}>Libellé</span>
                        <input value={term.label} onChange={(e) => updateTerm(i, { label: e.target.value })} className={inputClass} />
                      </label>
                      <label className="col-span-3 block">
                        <span className={labelClass}>%</span>
                        <input
                          type="number"
                          value={term.percentage}
                          onChange={(e) => updateTerm(i, { percentage: Number(e.target.value) })}
                          className={inputClass}
                        />
                      </label>
                      <button
                        type="button"
                        onClick={() => removeTerm(i)}
                        aria-label="Retirer l'échéance"
                        className="col-span-1 flex justify-center text-neutral-400 hover:text-destructive"
                      >
                        <Trash2 className="size-4" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {totalsSummary}
            </div>
          )}

          {/* Téléphone : actions en pleine largeur, « Annuler » en dessous. */}
          <div className="flex flex-col-reverse gap-2 pt-2 sm:flex-row sm:items-center sm:justify-between">
            <Button type="button" variant="outline" onClick={() => router.push(basePath)} className="rounded-full px-4">
              Annuler
            </Button>
            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
              {step > 0 && (
                <Button type="button" variant="outline" onClick={() => setStep((s) => s - 1)} className="rounded-full px-4">
                  Précédent
                </Button>
              )}
              {step < STEPS.length - 1 ? (
                <Button type="button" onClick={() => setStep((s) => s + 1)} className="rounded-full px-5">
                  Suivant
                </Button>
              ) : (
                <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
                  <Button
                    type="submit"
                    disabled={saving}
                    onClick={() => {
                      (window as unknown as { __quoteAction?: string }).__quoteAction = "save";
                    }}
                    variant="outline"
                    className="rounded-full px-4"
                  >
                    {saving ? <Loader2 className="size-4 animate-spin" /> : "Enregistrer"}
                  </Button>
                  <Button
                    type="submit"
                    disabled={saving}
                    onClick={() => {
                      (window as unknown as { __quoteAction?: string }).__quoteAction = "saveAndSend";
                    }}
                    className="gap-1.5 rounded-full px-5 shadow-sm"
                  >
                    {saving ? (
                      <Loader2 className="size-4 animate-spin" />
                    ) : (
                      <Send className="size-3.5" />
                    )}
                    Enregistrer & Envoyer
                  </Button>
                </div>
              )}
            </div>
          </div>
        </form>

        {savedQuoteForSend && (
          <SendDocumentModal templated
            open={sendOpen}
            onOpenChange={(isOpen) => {
              setSendOpen(isOpen);
              if (!isOpen) router.push(basePath);
            }}
            documentTitle={`Devis ${savedQuoteForSend.quote_number}`}
            documentNumber={savedQuoteForSend.quote_number}
            recipientName={savedQuoteForSend.client_name}
            suggestedEmails={
              selectedEntity?.emails && selectedEntity.emails.length > 0
                ? selectedEntity.emails
                : typeof savedQuoteForSend.lead === "object" && (savedQuoteForSend.lead as Lead)?.email
                ? [(savedQuoteForSend.lead as Lead).email]
                : []
            }
            onSend={async (emails, msg) => {
              const sent = await sendQuote(savedQuoteForSend.id, {
                recipient_emails: emails,
                message: msg,
              });
              if (sent.email_warning) alert(sent.email_warning);
              router.push(`${basePath}?sent=${savedQuoteForSend.id}`);
            }}
          />
        )}

        <div className="min-w-0 xl:sticky xl:top-6 xl:self-start">
          <p className={labelClass}>Aperçu</p>
          {settings ? (
            <>
              <DocumentPreviewCards
                pageCount={QUOTE_PAGE_COUNT}
                renderPage={(page) => (
                  <QuoteDocumentPages quote={draftDocument} settings={settings} accentColor={documentColor} onlyPage={page} />
                )}
              />
              <div className="mt-3">
                <span className={labelClass}>Couleur du document</span>
                <div className="flex flex-wrap gap-2">
                  {DOCUMENT_COLOR_SWATCHES.map((swatch) => (
                    <button
                      key={swatch}
                      type="button"
                      onClick={() => setDocumentColor(swatch)}
                      aria-label={swatch}
                      className="flex size-8 items-center justify-center rounded-lg ring-offset-2 transition-shadow"
                      style={{
                        backgroundColor: swatch,
                        boxShadow: documentColor === swatch ? "0 0 0 2px white, 0 0 0 4px #171717" : undefined,
                      }}
                    />
                  ))}
                </div>
              </div>
            </>
          ) : (
            <div className="flex h-40 w-full max-w-72 items-center justify-center rounded-xl bg-neutral-100">
              <Loader2 className="size-5 animate-spin text-neutral-400" />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
