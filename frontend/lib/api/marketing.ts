import { apiFetch } from "@/lib/api/client";
import type {
  BlogPost,
  Lead,
  LeadContactPerson,
  LeadDocumentItem,
  MarketingDashboard,
  PageSection,
  Paginated,
  Quote,
  QuotePaymentTerm,
  QuoteSettings,
  ShowcaseProject,
  SitePage,
  SiteSettings,
  SocialMediaCredentials,
  SocialPost,
  Specification,
  SpecificationListItem,
} from "@/lib/api/types";

export interface LeadInput {
  first_name: string;
  last_name: string;
  company_name?: string;
  email: string;
  phone?: string;
  source: string;
  message?: string;
  status?: string;
  qualification_score?: number;
  assigned_to_id?: string | null;
  estimated_value?: string | null;
  contacts?: LeadContactPerson[];
  documents?: LeadDocumentItem[];
}

export function listLeads() {
  // Toutes les colonnes du tunnel s'affichent d'un bloc : pas de pagination
  // côté écran, d'où la page large (plafonnée à 500 côté serveur).
  return apiFetch<Paginated<Lead>>("/api/v1/marketing/leads/?page_size=500");
}

export function createLead(data: LeadInput) {
  return apiFetch<Lead>("/api/v1/marketing/leads/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateLead(id: string, data: Partial<LeadInput>) {
  return apiFetch<Lead>(`/api/v1/marketing/leads/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteLead(id: string) {
  return apiFetch<void>(`/api/v1/marketing/leads/${id}/`, { method: "DELETE" });
}

export interface BlogPostInput {
  title: string;
  cover_image: string;
  content: string;
  status: string;
}

export function listBlogPosts() {
  return apiFetch<Paginated<BlogPost>>("/api/v1/marketing/cms/blog/");
}

export function createBlogPost(data: BlogPostInput) {
  return apiFetch<BlogPost>("/api/v1/marketing/cms/blog/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateBlogPost(id: string, data: Partial<BlogPostInput>) {
  return apiFetch<BlogPost>(`/api/v1/marketing/cms/blog/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteBlogPost(id: string) {
  return apiFetch<void>(`/api/v1/marketing/cms/blog/${id}/`, { method: "DELETE" });
}

export interface SocialPostInput {
  title: string;
  content: string;
  image_path?: string;
  additional_images?: string[];
  platform: string;
  scheduled_at?: string | null;
  notes?: string;
  tags?: string[];
}

export function listSocialPosts() {
  return apiFetch<Paginated<SocialPost>>("/api/v1/marketing/social-posts/");
}

export function createSocialPost(data: SocialPostInput) {
  return apiFetch<SocialPost>("/api/v1/marketing/social-posts/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateSocialPost(id: string, data: Partial<SocialPostInput>) {
  return apiFetch<SocialPost>(`/api/v1/marketing/social-posts/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteSocialPost(id: string) {
  return apiFetch<void>(`/api/v1/marketing/social-posts/${id}/`, { method: "DELETE" });
}

export function scheduleSocialPost(id: string) {
  return apiFetch<SocialPost>(`/api/v1/marketing/social-posts/${id}/schedule/`, { method: "POST" });
}

export function cancelSocialPost(id: string) {
  return apiFetch<SocialPost>(`/api/v1/marketing/social-posts/${id}/cancel/`, { method: "POST" });
}

export function getMarketingDashboard() {
  return apiFetch<MarketingDashboard>("/api/v1/marketing/dashboard/");
}

export function getSocialMediaCredentials() {
  return apiFetch<SocialMediaCredentials>("/api/v1/marketing/social-media-credentials/");
}

export function updateSocialMediaCredentials(data: Partial<SocialMediaCredentials>) {
  return apiFetch<SocialMediaCredentials>("/api/v1/marketing/social-media-credentials/", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export interface QuoteLineInput {
  service_title: string;
  description?: string;
  quantity: string;
  unit_price: string;
  amount_label?: string;
}

export interface QuoteInput {
  lead?: string | null;
  client_name?: string;
  intro_message?: string;
  subject?: string;
  description?: string;
  project_duration?: string;
  payment_terms?: QuotePaymentTerm[];
  expiry_date?: string | null;
  discount_amount?: string;
  document_color?: string;
  /** Client soumis à la retenue de TPS. */
  tps_subject?: boolean;
  lines: QuoteLineInput[];
}

export function listQuotes() {
  return apiFetch<Paginated<Quote>>("/api/v1/marketing/quotes/");
}

export function getQuote(id: string) {
  return apiFetch<Quote>(`/api/v1/marketing/quotes/${id}/`);
}

export function createQuote(data: QuoteInput) {
  return apiFetch<Quote>("/api/v1/marketing/quotes/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateQuote(id: string, data: Partial<QuoteInput>) {
  return apiFetch<Quote>(`/api/v1/marketing/quotes/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteQuote(id: string) {
  return apiFetch<void>(`/api/v1/marketing/quotes/${id}/`, { method: "DELETE" });
}

/** `email_warning` : le devis est passé « envoyé », mais au moins un mail
 * n'est pas parti (aucune adresse, ou échec vers certaines). */
export function sendQuote(id: string, options?: { recipient_emails?: string[]; message?: string }) {
  return apiFetch<Quote & { email_warning?: string }>(`/api/v1/marketing/quotes/${id}/send/`, {
    method: "POST",
    body: options ? JSON.stringify(options) : undefined,
  });
}

export function sendDocumentEmail(params: {
  recipient_emails: string[];
  subject?: string;
  message: string;
  document_title?: string;
  document_url?: string;
  document_type?: string;
  document_id?: string;
  document_number?: string;
  recipient_name?: string;
}) {
  const body = {
    ...params,
    subject: params.subject || `Soken's Digital - ${params.document_title || params.document_number || "Document"}`,
  };
  return apiFetch<{ status: string; sent_count: number; recipients: string[] }>("/api/v1/marketing/documents/send-email/", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function cloneQuote(id: string) {
  return apiFetch<Quote>(`/api/v1/marketing/quotes/${id}/clone/`, { method: "POST" });
}

export function convertQuoteToInvoice(id: string) {
  return apiFetch<{ id: string; invoice_number: string }>(`/api/v1/marketing/quotes/${id}/convert-to-invoice/`, {
    method: "POST",
  });
}

export function getQuoteSettings() {
  return apiFetch<QuoteSettings>("/api/v1/marketing/quote-settings/");
}

export function updateQuoteSettings(data: Partial<QuoteSettings>) {
  return apiFetch<QuoteSettings>("/api/v1/marketing/quote-settings/", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export interface SpecificationLineInput {
  interface_name: string;
  objective: string;
}

export interface SpecificationInput {
  spec_type: string;
  title: string;
  client_name?: string;
  intro_message?: string;
  description?: string;
  document_color?: string;
  status?: string;
  lines: SpecificationLineInput[];
}

export function listSpecifications() {
  return apiFetch<Paginated<SpecificationListItem>>("/api/v1/marketing/specifications/");
}

export function getSpecification(id: string) {
  return apiFetch<Specification>(`/api/v1/marketing/specifications/${id}/`);
}

export function createSpecification(data: SpecificationInput) {
  return apiFetch<Specification>("/api/v1/marketing/specifications/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateSpecification(id: string, data: Partial<SpecificationInput>) {
  return apiFetch<Specification>(`/api/v1/marketing/specifications/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteSpecification(id: string) {
  return apiFetch<void>(`/api/v1/marketing/specifications/${id}/`, { method: "DELETE" });
}

export function listPageSections(page: SitePage) {
  return apiFetch<PageSection[]>(`/api/v1/marketing/cms/page-sections/?page=${page}`);
}

export interface PageSectionInput {
  is_active?: boolean;
  kicker?: string;
  title?: string;
  subtitle?: string;
  cta_label?: string;
  cta_link?: string;
  cta_secondary_label?: string;
  cta_secondary_link?: string;
  items?: Record<string, unknown>[];
  extra?: Record<string, unknown>;
}

export function updatePageSection(id: string, data: PageSectionInput) {
  return apiFetch<PageSection>(`/api/v1/marketing/cms/page-sections/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export interface ShowcaseProjectInput {
  project_kind?: import("@/lib/api/types").ShowcaseProjectKind;
  communication?: import("@/lib/api/types").ShowcaseCommunication;
  slug?: string;
  category: string;
  sector: string;
  type: string;
  featured?: boolean;
  show_on_homepage?: boolean;
  order?: number;
  is_active?: boolean;
  status_tag?: string;
  tag?: string;
  title: string;
  description?: string;
  visual_icon?: string;
  project_url?: string;
  video_src?: string;
  images?: string[];
  scene_variants?: string[];
  client?: string;
  technologies?: string[];
  timeline?: string;
  lead_name?: string;
  lead_role?: string;
  challenge?: string;
  stats?: { value: string; label: string }[];
  solution?: string;
  solution_points?: string[];
  summary?: string;
  challenge_summary?: string;
  solution_summary?: string;
}

export function listShowcaseProjects() {
  return apiFetch<Paginated<ShowcaseProject>>("/api/v1/marketing/cms/showcase-projects/");
}

export function createShowcaseProject(data: ShowcaseProjectInput) {
  return apiFetch<ShowcaseProject>("/api/v1/marketing/cms/showcase-projects/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateShowcaseProject(id: string, data: Partial<ShowcaseProjectInput>) {
  return apiFetch<ShowcaseProject>(`/api/v1/marketing/cms/showcase-projects/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteShowcaseProject(id: string) {
  return apiFetch<void>(`/api/v1/marketing/cms/showcase-projects/${id}/`, { method: "DELETE" });
}

export function getSiteSettingsAdmin() {
  return apiFetch<SiteSettings>("/api/v1/marketing/cms/site-settings/");
}

export function updateSiteSettings(data: Partial<SiteSettings>) {
  return apiFetch<SiteSettings>("/api/v1/marketing/cms/site-settings/", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

// --- Modération des commentaires de blog (département Marketing & Communication) ---
// Les commentaires vivent dans Firestore (pas Postgres), voir
// backend/core/firestore_client.py — cette liste n'est donc pas paginée
// comme le reste de l'admin (pas de curseur Firestore exposé ici).

export type BlogCommentStatus = "VISIBLE" | "MASQUE";

export interface BlogCommentAdmin {
  id: string;
  slug: string;
  pseudo: string;
  text: string;
  status: BlogCommentStatus;
  flag_reason: "MOTS_INTERDITS" | "SIGNALEMENTS" | null;
  report_count: number;
  created_at: string | null;
  moderated_at: string | null;
  moderated_by: string | null;
}

export function listBlogComments(filters: { status?: BlogCommentStatus; slug?: string } = {}) {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.slug) params.set("slug", filters.slug);
  const qs = params.toString();
  return apiFetch<BlogCommentAdmin[]>(`/api/v1/marketing/cms/blog-comments/${qs ? `?${qs}` : ""}`);
}

export function moderateBlogComment(id: string, newStatus: BlogCommentStatus) {
  return apiFetch<{ status: BlogCommentStatus }>(`/api/v1/marketing/cms/blog-comments/${id}/moderate/`, {
    method: "POST",
    body: JSON.stringify({ status: newStatus }),
  });
}

export function deleteBlogComment(id: string) {
  return apiFetch<void>(`/api/v1/marketing/cms/blog-comments/${id}/`, { method: "DELETE" });
}

// --- Parcours des projets soumis (Marketing <-> Technique) ---

export type WorkflowStage =
  | "SOUMIS"
  | "CHEZ_TECHNIQUE"
  | "CDC_PRET"
  | "SOUMIS_CLIENT"
  | "VALIDE_CLIENT"
  | "EN_DEVELOPPEMENT";

export interface WorkflowAction {
  action: string;
  label: string;
}

export interface SubmittedProject {
  id: string;
  reference: string;
  first_name: string;
  last_name: string;
  company_name: string;
  email: string;
  phone: string;
  message: string;
  source: string;
  source_display: string;
  estimated_value: string | null;
  created_at: string;
  workflow_stage: WorkflowStage;
  workflow_stage_display: string;
  /** Cahier des charges déjà fourni par le client via le formulaire public
   * (distinct de `specification`, que Technique rédige plus tard). */
  attachment_url: string | null;
  attachment_name: string | null;
  specification: {
    id: string;
    spec_number: string;
    title: string;
    status: string;
  } | null;
  /** Actions que le rôle de l'utilisateur autorise à cette étape. Le serveur
   * les calcule pour que l'interface n'affiche pas de bouton qui échouerait. */
  available_actions: WorkflowAction[];
  /** Rejet ouvert à Marketing ET Technique, quelle que soit l'étape actuelle
   * (décision du 10/09/2026) — pas seulement au département qui la détient. */
  can_reject: boolean;
}

export function listSubmittedProjects(stages?: WorkflowStage[]) {
  const query = stages?.length ? `?${stages.map((s) => `stage=${s}`).join("&")}` : "";
  return apiFetch<SubmittedProject[]>(`/api/v1/marketing/submitted-projects/${query}`);
}

export function runWorkflowAction(
  leadId: string,
  action: string,
  specificationId?: string,
) {
  return apiFetch<SubmittedProject>(`/api/v1/marketing/leads/${leadId}/workflow/`, {
    method: "POST",
    body: JSON.stringify({
      action,
      ...(specificationId ? { specification_id: specificationId } : {}),
    }),
  });
}

/** Rejette une demande soumise — action très critique (voir
 * docs/ROADMAP_TECHNIQUE.md) : double confirmation exigée côté appelant. */
export function rejectLead(leadId: string, reason: string) {
  return apiFetch<SubmittedProject>(`/api/v1/marketing/leads/${leadId}/reject/`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

/** Télécharge le PDF du devis (le même que celui joint au mail du client).
 * fetch direct : apiFetch lit du JSON, ici la réponse est un fichier. */
export async function downloadQuotePdf(id: string, quoteNumber: string) {
  const { auth } = await import("@/lib/firebase/config");
  const token = auth.currentUser ? await auth.currentUser.getIdToken() : null;
  const base = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
  const response = await fetch(`${base}/api/v1/marketing/quotes/${id}/pdf/`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!response.ok) {
    // Message du serveur quand il y en a un (PDF non généré, accès refusé…).
    let detail = "";
    try {
      detail = (await response.json())?.detail ?? "";
    } catch {
      // réponse non JSON (page d'erreur)
    }
    throw new Error(detail || `Téléchargement du PDF impossible (erreur ${response.status}).`);
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `Devis-${quoteNumber}.pdf`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}


/** Joint un document à un lead (multipart — pas apiFetch, qui force le
 * JSON). Le serveur le range dans le bucket privé et renvoie le lead, dont
 * les liens de consultation sont signés à chaque lecture. */
export async function uploadLeadDocument(leadId: string, file: File) {
  const { auth } = await import("@/lib/firebase/config");
  const token = auth.currentUser ? await auth.currentUser.getIdToken() : null;
  const base = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`${base}/api/v1/marketing/leads/${leadId}/documents/`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
  });
  if (!response.ok) {
    let detail = "Téléversement du document impossible.";
    try {
      detail = (await response.json()).detail ?? detail;
    } catch {
      // pas de corps JSON
    }
    throw new Error(detail);
  }
  return (await response.json()) as Lead;
}
