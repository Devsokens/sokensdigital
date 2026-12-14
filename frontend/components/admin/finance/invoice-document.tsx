"use client";

import { Banner, Page, printColorAdjust } from "@/components/admin/marketing/document-print-primitives";
import type { InvoiceEditorContext } from "@/lib/api/finance";
import type { InvoiceLine } from "@/lib/api/types";

/* Facture, d'après le modèle papier de Soken's Digital — même mise en page
 * que le PDF (backend/finance/templates/finance/invoice_pdf.html). Modifier
 * les deux ensemble. */

export interface InvoiceDocumentData {
  invoice_number: string;
  client_name: string;
  issue_date: string;
  /** Échéance (AAAA-MM-JJ). */
  due_date?: string | null;
  lines: InvoiceLine[];
  /** Réduction HT, à part des lignes. */
  discount_amount: number;
  discount_reason: string;
  /** Taux décimal (0.18 = 18 %). */
  vat_rate: number;
  /** Contribution Spéciale de Solidarité, taux décimal (0.01 = 1 %). */
  css_rate?: number;
  /** Autres taxes, taux en %. */
  extra_taxes?: { name: string; percent: string }[];
  amount_paid: number;
  /** TPS retenue à la source par le client (régime en vigueur). false :
   * ancien régime, TPS ajoutée au TTC (factures validées avant le changement). */
  tps_retenue?: boolean;
  /** Client soumis à la retenue de TPS. */
  tps_subject?: boolean;
  /** Devis d'origine, rappelé dans l'encadré pour la traçabilité. */
  quote_number?: string | null;
}

/** QR code fiscal et code de contrôle (GET invoices/{id}/fiscal/). */
export interface InvoiceFiscal {
  signature: string;
  verification_url: string;
  qr_uri: string;
}

const frDate = (d?: string | null) => (d ? new Date(d).toLocaleDateString("fr-FR") : "");
const pct = (rate: number) => String(Math.round(rate * 1000) / 10).replace(".", ",");

function amount(value: number) {
  return new Intl.NumberFormat("fr-FR").format(Math.round(value));
}

function quantity(value: string) {
  const n = Number(value || 0);
  return Number.isInteger(n) ? String(n) : n.toFixed(2).replace(".", ",");
}

/** Mêmes calculs que le serveur (finance.models.Invoice.save) :
 * HT = lignes − réduction ; MTTC = HT + CSS (+ autres taxes) ; TPS = taux ×
 * MTTC, retenue par le client ; net à payer = MTTC − TPS. Ancien régime
 * (retenue = false) : TTC = HT + TPS + CSS, le client paie le TTC. */
export function invoiceTotals(
  lines: InvoiceLine[],
  discount: number,
  vatRate: number,
  paid: number,
  cssRate = 0.01,
  extraTaxes: { name: string; percent: string }[] = [],
  { retenue = true, subject = true }: { retenue?: boolean; subject?: boolean } = {},
) {
  const round = (v: number) => Math.round(v * 100) / 100;
  const subtotal = lines.reduce((sum, l) => sum + (Number(l.quantity) || 0) * (Number(l.unit_price) || 0), 0);
  const ht = subtotal - discount;
  const css = round(ht * cssRate);
  const extras = extraTaxes.map((t) => ({ ...t, amount: Math.round(ht * (Number(t.percent) || 0)) / 100 }));
  const added = css + extras.reduce((sum, t) => sum + t.amount, 0);
  if (retenue) {
    const ttc = round(ht + added);
    const vat = round(ttc * (subject ? vatRate : 0));
    const net = ttc - vat;
    return { subtotal, discount, ht, vat, css, extras, ttc, net, retenue, paid, due: Math.max(net - paid, 0) };
  }
  const vat = round(ht * vatRate);
  const ttc = ht + vat + added;
  return { subtotal, discount, ht, vat, css, extras, ttc, net: ttc, retenue, paid, due: Math.max(ttc - paid, 0) };
}

export function InvoiceDocument({
  invoice,
  settings,
  accentColor,
  fiscal,
}: {
  invoice: InvoiceDocumentData;
  settings: InvoiceEditorContext["settings"];
  accentColor: string;
  fiscal?: InvoiceFiscal | null;
}) {
  const cssRate = invoice.css_rate ?? 0.01;
  const totals = invoiceTotals(invoice.lines, invoice.discount_amount, invoice.vat_rate, invoice.amount_paid, cssRate, invoice.extra_taxes ?? [], {
    retenue: invoice.tps_retenue ?? true,
    subject: invoice.tps_subject ?? true,
  });
  const row = "px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase";
  const val = "px-2.5 py-0.5 text-right whitespace-nowrap";
  const clientLabel = invoice.client_name || "Client";
  const lines = invoice.lines.filter((l) => l.description || Number(l.unit_price));

  return (
    <Page first>
      <div className="relative">
        <Banner accentColor={accentColor} tall />
        <div className="absolute top-[34px] right-12 w-[272px] rounded-lg bg-white px-5 py-4 text-[11.5px]" style={printColorAdjust}>
          <p className="text-xl font-bold tracking-wide" style={{ color: accentColor }}>FACTURE</p>
          <p className="text-[13px] font-bold whitespace-nowrap" style={{ color: accentColor }}>
            N° {invoice.invoice_number || "—"}
          </p>
          <p className="mt-2">Date : {frDate(invoice.issue_date) || "—"}</p>
          {invoice.due_date && <p className="mt-2">Échéance : {frDate(invoice.due_date)}</p>}
          <p className="mt-2">Client : {clientLabel}</p>
          {invoice.quote_number && <p className="mt-1 text-[10px] text-neutral-500">Réf. devis : {invoice.quote_number}</p>}
        </div>
      </div>

      <div className="px-14 pt-12 pb-6 text-[11.5px] leading-snug text-neutral-900">
        <div className="pl-6 leading-relaxed text-neutral-800">
          <p className="mb-1 text-sm font-bold text-neutral-900">SOKEN&apos;S DIGITAL</p>
          {settings.company_address.split("\n").map((line, i) => (
            <p key={i}>{line}</p>
          ))}
          {settings.company_phone && <p>Tél : {settings.company_phone}</p>}
          {settings.company_email && <p>Mail : {settings.company_email}</p>}
          {(settings.company_rccm || settings.company_nif) && (
            <p className="mt-1.5 text-[10px] tracking-wide text-neutral-500">
              {[settings.company_rccm && `RCCM : ${settings.company_rccm}`, settings.company_nif && `NIF : ${settings.company_nif}`]
                .filter(Boolean)
                .join("  ·  ")}
            </p>
          )}
        </div>
        <p className="mt-4 pl-6 text-[13.5px] font-bold">FACTURÉ À : {clientLabel}</p>

        <table className="mt-7 w-full border-collapse">
          <thead>
            <tr style={{ background: accentColor, ...printColorAdjust }}>
              {["Description", "Qté", "Prix unitaire", "Total"].map((label, i) => (
                <th
                  key={label}
                  className={`border border-neutral-300 px-2.5 py-4 text-center font-normal tracking-wide text-white uppercase ${["w-1/2", "w-[8%]", "w-1/4", ""][i]}`}
                >
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {lines.map((line, i) => (
              <tr key={i} className="align-top">
                <td className="border border-neutral-400 px-2.5 py-3 whitespace-pre-line">{line.description.trim()}</td>
                <td className="border border-neutral-400 px-2.5 py-3 text-center">{quantity(line.quantity)}</td>
                <td className="border border-neutral-400 px-2.5 py-3 text-center">
                  <span className="font-bold">{amount(Number(line.unit_price) || 0)}</span>
                  {line.note && <span className="mt-0.5 block text-[10px] leading-snug">{line.note}</span>}
                </td>
                <td className="border border-neutral-400 px-2.5 py-3 text-center">
                  {amount((Number(line.quantity) || 0) * (Number(line.unit_price) || 0))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="mt-11 flex items-start justify-between gap-6">
          <div className="pt-11">
            {settings.payment_methods.length > 0 && (
              <>
                <p className="text-[13px] font-bold" style={{ color: accentColor }}>
                  MOYENS DE PAIEMENT :
                </p>
                <ul className="mt-3 list-disc space-y-0.5 pl-4 text-[10.5px]">
                  {settings.payment_methods.map((method, i) => (
                    <li key={i}>{method.label}</li>
                  ))}
                </ul>
              </>
            )}
          </div>
          <table className="border-collapse text-xs">
            <tbody>
              {totals.discount > 0 && (
                <>
                  <tr className="text-[10.5px]">
                    <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">Sous-total</td>
                    <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(totals.subtotal)} FCFA</td>
                  </tr>
                  <tr className="text-[10.5px]">
                    <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">
                      Réduction{invoice.discount_reason ? ` (${invoice.discount_reason})` : ""}
                    </td>
                    <td className="px-2.5 py-0.5 text-right whitespace-nowrap text-red-700">− {amount(totals.discount)} FCFA</td>
                  </tr>
                </>
              )}
              {totals.retenue ? (
                <>
                  {/* TPS retenue à la source : MHT, CSS, MTTC, TPS retenue, net à payer (comme le PDF). */}
                  <tr className="text-[10.5px]">
                    <td className={row}>Prestation (MHT)</td>
                    <td className={val}>{amount(totals.ht)} FCFA</td>
                  </tr>
                  {cssRate > 0 && (
                    <tr className="text-[10.5px]">
                      <td className={row}>CSS {pct(cssRate)} %</td>
                      <td className={val}>{amount(totals.css)} FCFA</td>
                    </tr>
                  )}
                  {totals.extras.map((tax) => (
                    <tr key={tax.name} className="text-[10.5px]">
                      <td className={row}>{tax.name} {String(Number(tax.percent)).replace(".", ",")} %</td>
                      <td className={val}>{amount(tax.amount)} FCFA</td>
                    </tr>
                  ))}
                  <tr className="text-[10.5px]">
                    <td className={row}>MTTC</td>
                    <td className={val}>{amount(totals.ttc)} FCFA</td>
                  </tr>
                  {totals.vat > 0 && (
                    <tr className="text-[10.5px]">
                      <td className={row}>
                        TPS {pct(invoice.vat_rate)} %
                        <span className="block text-[8.5px] normal-case tracking-normal">retenue, déclarée et reversée aux impôts par le client</span>
                      </td>
                      <td className={val}>− {amount(totals.vat)} FCFA</td>
                    </tr>
                  )}
                  <tr>
                    <td className="px-2.5 py-[7px] text-right tracking-wide uppercase" style={{ color: accentColor }}>Net à payer</td>
                    <td className="min-w-[92px] px-2.5 py-[7px] text-right whitespace-nowrap text-white" style={{ background: accentColor, ...printColorAdjust }}>
                      {amount(totals.net)} FCFA
                    </td>
                  </tr>
                </>
              ) : (
              <>
              {(invoice.vat_rate > 0 || cssRate > 0 || totals.extras.length > 0) && (
                <>
                  <tr className="text-[10.5px]">
                    <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">Total HT</td>
                    <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(totals.ht)} FCFA</td>
                  </tr>
                  <tr className="text-[10.5px]">
                    <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">
                      TPS {Math.round(invoice.vat_rate * 1000) / 10} %
                    </td>
                    <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(totals.vat)} FCFA</td>
                  </tr>
                  {cssRate > 0 && (
                    <tr className="text-[10.5px]">
                      <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">
                        CSS {Math.round(cssRate * 1000) / 10} %
                      </td>
                      <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(totals.css)} FCFA</td>
                    </tr>
                  )}
                  {totals.extras.map((tax) => (
                    <tr key={tax.name} className="text-[10.5px]">
                      <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">
                        {tax.name} {String(Number(tax.percent)).replace(".", ",")} %
                      </td>
                      <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(tax.amount)} FCFA</td>
                    </tr>
                  ))}
                </>
              )}
              <tr className="text-[10.5px]">
                <td className="px-2.5 py-0.5 text-right tracking-wide text-neutral-500 uppercase">Total TTC</td>
                <td className="px-2.5 py-0.5 text-right whitespace-nowrap">{amount(totals.ttc)} FCFA</td>
              </tr>
              <tr>
                <td className="px-2.5 py-[7px] text-right tracking-wide uppercase" style={{ color: accentColor }}>Total à payer</td>
                <td className="min-w-[92px] px-2.5 py-[7px] text-right whitespace-nowrap text-white" style={{ background: accentColor, ...printColorAdjust }}>
                  {amount(totals.ttc)} FCFA
                </td>
              </tr>
              </>
              )}
              <tr>
                <td className="px-2.5 py-[7px] text-right tracking-wide uppercase" style={{ color: accentColor }}>Déjà payé</td>
                <td className="px-2.5 py-[7px] text-right whitespace-nowrap" style={{ borderBottom: `2px solid ${accentColor}` }}>
                  {amount(totals.paid)} FCFA
                </td>
              </tr>
              <tr>
                <td className="px-2.5 py-[7px] text-right tracking-wide uppercase" style={{ color: accentColor }}>Reste à payer</td>
                <td className="px-2.5 py-[7px] text-right whitespace-nowrap">{amount(totals.due)} FCFA</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div className="mt-14">
          <p className="pl-6 text-[13px] font-bold" style={{ color: accentColor }}>
            ACCEPTÉ PAR :
          </p>
          <div className="mt-5 grid grid-cols-2">
            <Signer who={clientLabel} />
            <Signer who="SOKEN'S DIGITAL" image={settings.company_stamp_url} alt="Cachet Soken's Digital" />
          </div>
        </div>

        <div className="mt-6 flex gap-4 text-[9.5px] leading-normal text-neutral-600">
          <div className="w-[88px] shrink-0">
            {fiscal?.qr_uri && (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={fiscal.qr_uri} alt="QR code fiscal" className="size-[88px]" />
            )}
          </div>
          <div className="space-y-1">
            <p className="text-[10px] font-bold text-neutral-800">QR code fiscal — vérification de l&apos;authenticité</p>
            <p>
              Scannez ce QR code pour vérifier que cette facture a bien été émise par Soken&apos;s Digital et que ses montants n&apos;ont pas été modifiés.
              {fiscal?.signature && <> Code de contrôle : <strong>{fiscal.signature}</strong>.</>}
            </p>
            {fiscal?.verification_url && <p className="break-all">{fiscal.verification_url}</p>}
            <p>
              Montants exprimés en francs CFA (XAF). TPS {pct(invoice.vat_rate)} %
              {cssRate > 0 && ` et CSS ${pct(cssRate)} % (Contribution Spéciale de Solidarité)`}
              {totals.extras.map((t) => `, ${t.name} ${String(Number(t.percent)).replace(".", ",")} %`).join("")} calculées sur le montant hors taxes.{" "}
              {invoice.due_date ? `Paiement à régler au plus tard le ${frDate(invoice.due_date)}.` : "Paiement à réception de facture."} Tout retard de
              paiement peut donner lieu à des pénalités de retard. Pas d&apos;escompte pour paiement anticipé.
              {invoice.quote_number && ` Facture émise en application du devis ${invoice.quote_number}.`}
            </p>
          </div>
        </div>
      </div>

      {/* Note propre aux factures, ancrée en bas de la page A4. */}
      {settings.invoice_footer_note && (
        <p className="mt-auto pr-14 pb-6 pl-[150px] text-[9.5px] leading-relaxed whitespace-pre-line text-neutral-600">
          {settings.invoice_footer_note}
        </p>
      )}
    </Page>
  );
}

function Signer({ who, image, alt }: { who: string; image?: string; alt?: string }) {
  return (
    <div className="flex items-center">
      <p className="w-[42%] pl-9 text-[10.5px] font-bold">{who}</p>
      <div className="relative flex h-[76px] w-[148px] items-center justify-center rounded-md bg-white" style={printColorAdjust}>
        {image ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={image} alt={alt ?? ""} className="max-h-[66px] max-w-[136px] object-contain" />
        ) : (
          <span className="absolute inset-x-0 top-[5px] text-center text-[6.5px] text-neutral-400 italic">
            Signature suivi de la mention lu et approuvé
          </span>
        )}
      </div>
    </div>
  );
}
