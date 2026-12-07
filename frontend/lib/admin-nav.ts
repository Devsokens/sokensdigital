import {
  LayoutDashboard,
  Users,
  Building2,
  UserCog,
  ScrollText,
  Target,
  Newspaper,
  CalendarClock,
  FileText,
  Clock,
  Banknote,
  FolderKanban,
  MessageSquare,
  Lock,
  BookOpen,
  Receipt,
  Landmark,
  Percent,
  PieChart,
  Settings,
  Contact2,
  BookUser,
  ClipboardList,
  ShoppingCart,
  Wallet,
  ArrowDownToLine,
  Wrench,
  Repeat,
  Headset,
  Library,
  Inbox,
  type LucideIcon,
  Activity,
  CalendarDays,
  Mail,
} from "lucide-react";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Matches a key in backend/core/constants.py's MODULES and
   * lib/admin/permission-modules.ts's PERMISSION_MODULES — used to filter
   * this item out of the nav (and block direct URL access) for a role
   * whose Role.permissions doesn't include it. */
  moduleKey: string;
  /** Libellé court, pour l'arc de navigation mobile : les bulles y sont
   * disposées en cercle autour de l'icône du département, et un nom comme
   * « Rapprochement bancaire » y recouvre ses voisins. Facultatif — sans
   * lui, `label` est utilisé tel quel. */
  shortLabel?: string;
  /** Optional sub-grouping within a section — rendered as a small
   * secondary heading in the sidebar (e.g. "RH" items inside the
   * "Administration" section). Purely cosmetic, doesn't affect
   * findNavMatch/filterSectionsByAccess. */
  group?: string;
  /** Module pas encore ouvert : affiché grisé avec une étiquette
   * « Bientôt », non cliquable, et absent de la recherche rapide. */
  comingSoon?: boolean;
}

export interface NavSection {
  title: string;
  items: NavItem[];
}

/** Single source of truth for the sidebar AND the header's breadcrumb/quick
 * search — both need to know "which section + label does this URL belong
 * to", so it lives here instead of being duplicated. */
export const ADMIN_SECTIONS: NavSection[] = [
  {
    title: "Général",
    items: [
      { label: "Tableau de bord", shortLabel: "Dashboard", href: "/admin", icon: LayoutDashboard, moduleKey: "dashboard" },
      { label: "Messagerie", href: "/admin/messagerie", icon: MessageSquare, moduleKey: "messagerie" },
      { label: "Agenda", href: "/admin/agenda", icon: CalendarDays, moduleKey: "agenda" },
    ],
  },
  {
    title: "Administration",
    items: [
      { label: "Clients", href: "/admin/rh/clients", icon: Contact2, moduleKey: "clients" },
      // Même module de droits que Clients : un contact est une donnée CRM.
      { label: "Contacts", href: "/admin/rh/contacts", icon: BookUser, moduleKey: "clients" },
      { label: "Utilisateurs & Rôles", shortLabel: "Utilisateurs", href: "/admin/rh/utilisateurs", icon: UserCog, moduleKey: "utilisateurs" },
      { label: "Audit Log", href: "/admin/rh/audit-log", icon: ScrollText, moduleKey: "audit-log" },
      { label: "Besoins", href: "/admin/rh/besoins", icon: Banknote, moduleKey: "besoins" },
      // RH — sous-interface d'Administration, regroupée visuellement dans
      // la sidebar (voir AdminSidebar) plutôt qu'être son propre
      // département de premier niveau.
      { label: "Tableau de bord", shortLabel: "Dashboard", href: "/admin/rh/dashboard", icon: LayoutDashboard, moduleKey: "rh-dashboard", group: "RH" },
      { label: "Employés", href: "/admin/rh", icon: Users, moduleKey: "employes", group: "RH" },
      // Contrats de travail ET contrats clients (même éditeur, voir employment-contract-editor).
      { label: "Contrats", href: "/admin/rh/contrats-travail", icon: ScrollText, moduleKey: "employes", group: "RH" },
      { label: "Départements", href: "/admin/rh/departements", icon: Building2, moduleKey: "departements", group: "RH" },
    ],
  },
  {
    title: "Marketing & Commercial",
    items: [
      { label: "Dashboard", href: "/admin/marketing/dashboard", icon: LayoutDashboard, moduleKey: "marketing-dashboard" },
      { label: "Projets soumis", shortLabel: "Soumis", href: "/admin/marketing/projets-soumis", icon: Inbox, moduleKey: "projets-soumis" },
      { label: "Gestion de contenu", shortLabel: "Contenu", href: "/admin/marketing/blog", icon: Newspaper, moduleKey: "contenu" },
      { label: "Plan Éditorial", shortLabel: "Éditorial", href: "/admin/marketing/plan-editorial", icon: CalendarClock, moduleKey: "plan-editorial", comingSoon: true },
      { label: "Tunnel commercial", shortLabel: "Tunnel", href: "/admin/marketing/leads", icon: Target, moduleKey: "leads" },
      { label: "Devis", href: "/admin/marketing/devis", icon: FileText, moduleKey: "devis" },
      { label: "Offres de service", shortLabel: "Offres", href: "/admin/marketing/offres-de-service", icon: FileText, moduleKey: "devis" },
      { label: "Abonnements communication", shortLabel: "Abonnements", href: "/admin/marketing/abonnements", icon: Repeat, moduleKey: "abonnements-communication" },
      { label: "Analytique web", shortLabel: "Analytique", href: "/admin/marketing/analytique", icon: Activity, moduleKey: "analytique-marketing" },
      { label: "Cahier des charges", shortLabel: "Cahier", href: "/admin/marketing/cahier-des-charges", icon: ClipboardList, moduleKey: "cahier-des-charges" },
      { label: "Besoins", href: "/admin/marketing/besoins", icon: Banknote, moduleKey: "besoins" },
    ],
  },
  {
    title: "Technique",
    items: [
      // « Projets soumis » est un onglet de cette page (components/admin/technique/projects-hub.tsx).
      { label: "Projets", href: "/admin/technique/projets", icon: FolderKanban, moduleKey: "projets" },
      { label: "Timesheets", href: "/admin/technique/timesheets", icon: Clock, moduleKey: "timesheets", comingSoon: true },
      { label: "Maintenance", href: "/admin/technique/maintenance", icon: Wrench, moduleKey: "maintenance" },
      { label: "Abonnements maintenance", shortLabel: "Abonnements", href: "/admin/technique/abonnements", icon: Repeat, moduleKey: "abonnements-maintenance" },
      { label: "Besoins", href: "/admin/technique/decaissements", icon: Banknote, moduleKey: "besoins" },
      { label: "Devis", href: "/admin/technique/devis", icon: FileText, moduleKey: "devis" },
      { label: "Cahier des charges", shortLabel: "Cahier", href: "/admin/technique/cahier-des-charges", icon: ClipboardList, moduleKey: "cahier-des-charges" },
      { label: "Analytique web", shortLabel: "Analytique", href: "/admin/technique/analytique", icon: Activity, moduleKey: "analytique-technique" },
    ],
  },
  {
    title: "Finance & Comptabilité",
    items: [
      { label: "Analytique", href: "/admin/finance/dashboard", icon: PieChart, moduleKey: "finance-dashboard" },
      { label: "Clôture comptable", shortLabel: "Clôture", href: "/admin/finance/cloture", icon: Lock, moduleKey: "cloture" },
      { label: "Grand Livre", href: "/admin/finance/grand-livre", icon: BookOpen, moduleKey: "grand-livre", comingSoon: true },
      { label: "Facturation", href: "/admin/finance/facturation", icon: Receipt, moduleKey: "facturation" },
      { label: "Encaissements", href: "/admin/finance/encaissements", icon: ArrowDownToLine, moduleKey: "encaissements" },
      { label: "Rapprochement bancaire", shortLabel: "Rappro.", href: "/admin/finance/rapprochement", icon: Landmark, moduleKey: "rapprochement", comingSoon: true },
      { label: "Fiscalité (TPS)", shortLabel: "TPS", href: "/admin/finance/tva", icon: Percent, moduleKey: "tva" },
      { label: "Opérations d'achats", shortLabel: "Achats", href: "/admin/finance/achats", icon: ShoppingCart, moduleKey: "achats" },
      // Tous les besoins des départements : validation signée Comptable puis Gérant.
      { label: "Décaissements", href: "/admin/finance/decaissements", icon: Banknote, moduleKey: "decaissements" },
      { label: "Besoins", href: "/admin/finance/besoins", icon: Banknote, moduleKey: "besoins" },
      { label: "Trésorerie", href: "/admin/finance/tresorerie", icon: Wallet, moduleKey: "tresorerie" },
      { label: "Charges mensuelles", shortLabel: "Charges", href: "/admin/finance/charges", icon: Receipt, moduleKey: "charges" },
    ],
  },
  {
    title: "Support Client",
    items: [
      { label: "Tickets", href: "/admin/support/tickets", icon: Headset, moduleKey: "tickets" },
      { label: "Base de connaissances", shortLabel: "Connaissances", href: "/admin/support/base-connaissances", icon: Library, moduleKey: "base-connaissances" },
      { label: "Besoins", href: "/admin/support/besoins", icon: Banknote, moduleKey: "besoins" },
    ],
  },
  {
    title: "Paramètres",
    items: [
      { label: "Réseaux sociaux", href: "/admin/parametres/reseaux-sociaux", icon: Settings, moduleKey: "parametres" },
      { label: "E-mail", href: "/admin/parametres/email", icon: Mail, moduleKey: "parametres" },
    ],
  },
];

/** One representative icon per section — used by the header's department
 * switcher and the mobile bottom nav, which both need a single glyph per
 * department rather than the per-item icons above. */
export const SECTION_ICONS: Record<string, LucideIcon> = {
  "Général": LayoutDashboard,
  "Administration": Users,
  "Marketing & Commercial": Target,
  "Technique": FolderKanban,
  "Finance & Comptabilité": PieChart,
  "Support Client": Headset,
  "Paramètres": Settings,
};

/** Short, single-word labels for the mobile bottom nav — the full section
 * titles ("Administration", "Finance & Comptabilité"...) don't fit
 * under a 5-column icon row without truncating illegibly. */
export const SECTION_SHORT_LABELS: Record<string, string> = {
  "Général": "Accueil",
  "Administration": "Admin",
  "Marketing & Commercial": "Marketing",
  "Technique": "Technique",
  "Finance & Comptabilité": "Finance",
  "Support Client": "Support",
  "Paramètres": "Réglages",
};

/** Longest-prefix match — /admin/rh/departements should resolve to the
 * "Départements" item, not fall through to a shorter, unrelated prefix. */
export function findNavMatch(
  pathname: string,
  sections: NavSection[] = ADMIN_SECTIONS
): { section: NavSection; item: NavItem } | null {
  let best: { section: NavSection; item: NavItem } | null = null;
  for (const section of sections) {
    for (const item of section.items) {
      const matches = pathname === item.href || pathname.startsWith(`${item.href}/`);
      if (matches && (!best || item.href.length > best.item.href.length)) {
        best = { section, item };
      }
    }
  }
  return best;
}

/** ADMIN_SECTIONS narrowed to what the current role can see — items whose
 * moduleKey fails canAccess are dropped, and any section left with zero
 * items is dropped entirely (no empty department header/rail icon). */
export function filterSectionsByAccess(
  sections: NavSection[],
  canAccessModule: (moduleKey: string) => boolean
): NavSection[] {
  return sections
    .map((section) => ({ ...section, items: section.items.filter((item) => canAccessModule(item.moduleKey)) }))
    .filter((section) => section.items.length > 0);
}
