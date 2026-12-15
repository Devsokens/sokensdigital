"use client";

import { useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";

/* Actualisation automatique, sans gêner l'utilisateur ni charger le serveur.
 *
 * 1. Données : toutes les 30 s (onglet visible), on demande au serveur sa
 *    « version des données » — un simple compteur en mémoire, sans base de
 *    données (backend core/performance.py). Le signal « app:refresh » n'est
 *    émis QUE si elle a changé depuis le dernier chargement, et seulement
 *    quand l'utilisateur ne fait rien (pas de saisie en cours, aucune fenêtre
 *    ouverte, pas d'action depuis 20 s) ; sinon il attend qu'il ait fini.
 *    Filet de sécurité : une actualisation au plus toutes les 10 min même
 *    sans changement signalé, et au retour sur l'onglet après une absence.
 *    Les écrans abonnés via useAutoRefresh() rechargent leurs données en
 *    arrière-plan, sans écran de chargement ni perte de filtres.
 * 2. Nouvelle version : la version déployée est comparée à celle chargée
 *    (toutes les 5 min et au retour sur l'onglet). Si elle a changé : la
 *    page se recharge d'elle-même si l'onglet est caché, sinon un petit
 *    bandeau propose « Actualiser » — jamais de rechargement en pleine saisie.
 *
 * Temps réel pour la comptabilité, les devis, les factures et les contrats
 * (modules REALTIME_SCOPES) : la version est vérifiée toutes les 4 s et
 * l'écran se recharge dès qu'un de ces modules change, sans attendre
 * l'inactivité — seulement pas pendant une saisie ou avec une fenêtre ouverte.
 *
 * La messagerie et les notifications sont déjà en temps réel (Firestore). */

const REFRESH_EVENT = "app:refresh";
const DATA_INTERVAL_MS = 4_000;
// Autres modules : vérifiés toutes les 30 s, actualisés une fois l'utilisateur inactif.
const SLOW_INTERVAL_MS = 30_000;
// Modules Django suivis en temps réel : comptabilité et factures (finance),
// trésorerie, devis et contrats (marketing), abonnements (services), achats.
const REALTIME_SCOPES = ["finance", "treasury", "marketing", "services", "procurement"];
const SAFETY_REFRESH_MS = 10 * 60_000;
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
const VERSION_INTERVAL_MS = 5 * 60_000;
const IDLE_AFTER_MS = 20_000;
// Personne devant l'écran depuis 5 min : vérification espacée à 20 s
// (au lieu de 4 s) — 5 fois moins de requêtes pour un onglet oublié.
const AWAY_AFTER_MS = 5 * 60_000;
const AWAY_INTERVAL_MS = 20_000;
const CURRENT_BUILD = process.env.NEXT_PUBLIC_BUILD_ID ?? "dev";

let lastInteraction = Date.now();

function userIsEditing(): boolean {
  const el = document.activeElement as HTMLElement | null;
  if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)) return true;
  return Boolean(document.querySelector('[role="dialog"], [data-popup-open], [data-open]'));
}

function userIsBusy(): boolean {
  if (Date.now() - lastInteraction < IDLE_AFTER_MS) return true;
  const el = document.activeElement as HTMLElement | null;
  if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable)) return true;
  // Fenêtre modale, panneau latéral ou menu ouvert.
  return Boolean(document.querySelector('[role="dialog"], [data-popup-open], [data-open]'));
}

type RefreshDetail = { scopes: string[] | "all" };

/** Recharge les données de l'écran à chaque signal d'actualisation.
 * `scopes` (modules Django : "finance", "treasury"…) : ne recharger que si
 * l'un d'eux a changé — moins de requêtes pour les écrans spécialisés. Sans
 * `scopes`, l'écran suit toute modification. */
export function useAutoRefresh(callback: () => unknown, scopes?: string[]) {
  const ref = useRef(callback);
  const scopesKey = scopes?.join(",") ?? "";
  useEffect(() => {
    ref.current = callback;
  });
  useEffect(() => {
    const wanted = scopesKey ? scopesKey.split(",") : null;
    const handler = (event: Event) => {
      if (!navigator.onLine) return;
      const changed = (event as CustomEvent<RefreshDetail>).detail?.scopes ?? "all";
      if (wanted && changed !== "all" && !wanted.some((s) => changed.includes(s))) return;
      try {
        const result = ref.current();
        if (result && typeof (result as Promise<unknown>).catch === "function") {
          (result as Promise<unknown>).catch(() => {});
        }
      } catch {
        /* une actualisation ratée sera retentée au prochain signal */
      }
    };
    window.addEventListener(REFRESH_EVENT, handler);
    return () => window.removeEventListener(REFRESH_EVENT, handler);
  }, [scopesKey]);
}

export function AutoRefresh() {
  const [newVersion, setNewVersion] = useState(false);

  useEffect(() => {
    const touch = () => {
      lastInteraction = Date.now();
    };
    const events = ["pointerdown", "keydown", "wheel", "touchstart"] as const;
    events.forEach((e) => window.addEventListener(e, touch, { passive: true }));
    // Présence (souris qui bouge) : ne retarde pas les actualisations, sert
    // seulement à savoir si quelqu'un est devant l'écran.
    let lastPresence = Date.now();
    const present = () => {
      lastPresence = Date.now();
    };
    window.addEventListener("pointermove", present, { passive: true });

    let hiddenSince = 0;
    let lastEmit = Date.now();
    let dataVersion: string | null = null;
    let scopeVersions: Record<string, string> = {};
    let refreshPending = false;
    // Modules modifiés depuis le dernier signal ("all" : tout recharger).
    let pendingScopes: Set<string> | "all" = new Set();
    const emit = (scopes: string[] | "all" = "all") => {
      lastEmit = Date.now();
      refreshPending = false;
      pendingScopes = new Set();
      window.dispatchEvent(new CustomEvent<RefreshDetail>(REFRESH_EVENT, { detail: { scopes } }));
    };

    // Réponse minuscule et gratuite côté serveur (ni base ni Redis).
    async function checkDataVersion() {
      try {
        const res = await fetch(`${API_BASE_URL}/api/v1/changes/`, { cache: "no-store" });
        if (!res.ok) return;
        const { v, s } = (await res.json()) as { v?: string; s?: Record<string, string> };
        if (!v) return;
        if (dataVersion !== null && v !== dataVersion) {
          refreshPending = true;
          if (!s || pendingScopes === "all") {
            pendingScopes = "all";
          } else {
            for (const [scope, version] of Object.entries(s)) {
              if (scopeVersions[scope] !== version) pendingScopes.add(scope);
            }
          }
        }
        dataVersion = v;
        if (s) scopeVersions = s;
      } catch {
        /* serveur endormi ou hors ligne : on réessaiera */
      }
    }

    let lastSlowCheck = 0;
    let lastPoll = 0;
    const dataTimer = window.setInterval(async () => {
      if (document.visibilityState !== "visible" || !navigator.onLine) return;
      const away = Date.now() - Math.max(lastInteraction, lastPresence) > AWAY_AFTER_MS;
      if (away && Date.now() - lastPoll < AWAY_INTERVAL_MS) return;
      lastPoll = Date.now();
      await checkDataVersion();
      const realtime =
        refreshPending && pendingScopes !== "all" && [...pendingScopes].some((s) => REALTIME_SCOPES.includes(s));
      if (realtime) {
        // Comptabilité, devis, factures, contrats : tout de suite.
        if (!userIsEditing()) emit([...(pendingScopes as Set<string>)]);
        return;
      }
      if (Date.now() - lastSlowCheck < SLOW_INTERVAL_MS) return;
      lastSlowCheck = Date.now();
      if (userIsBusy()) return;
      if (refreshPending) emit(pendingScopes === "all" ? "all" : [...pendingScopes]);
      else if (Date.now() - lastEmit > SAFETY_REFRESH_MS) emit("all");
    }, DATA_INTERVAL_MS);
    checkDataVersion();

    let reloadPending = false;
    async function checkVersion() {
      try {
        const res = await fetch("/api/version", { cache: "no-store" });
        if (!res.ok) return;
        const { build } = (await res.json()) as { build?: string };
        if (build && CURRENT_BUILD !== "dev" && build !== CURRENT_BUILD) {
          if (document.visibilityState === "hidden") {
            reloadPending = true;
          } else {
            setNewVersion(true);
          }
        }
      } catch {
        /* hors ligne : on réessaiera */
      }
    }
    const versionTimer = window.setInterval(checkVersion, VERSION_INTERVAL_MS);

    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        hiddenSince = Date.now();
        return;
      }
      // Retour sur l'onglet : nouvelle version en attente → rechargement
      // immédiat (l'utilisateur n'était pas en train de travailler dessus).
      if (reloadPending) {
        window.location.reload();
        return;
      }
      if (hiddenSince && Date.now() - hiddenSince > 15_000) {
        emit();
        checkVersion();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      events.forEach((e) => window.removeEventListener(e, touch));
      window.removeEventListener("pointermove", present);
      window.clearInterval(dataTimer);
      window.clearInterval(versionTimer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  if (!newVersion) return null;
  return (
    <div className="fixed inset-x-0 bottom-20 z-[60] flex justify-center px-4 print:hidden lg:bottom-6">
      <div className="flex items-center gap-3 rounded-full bg-neutral-900 py-2 pr-2 pl-4 text-sm text-white shadow-lg">
        <span>Une mise à jour est disponible.</span>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="flex items-center gap-1.5 rounded-full bg-white px-3 py-1 text-xs font-semibold text-neutral-900"
        >
          <RefreshCw className="size-3.5" /> Actualiser
        </button>
        <button type="button" onClick={() => setNewVersion(false)} aria-label="Plus tard" className="px-1 text-xs text-white/60 hover:text-white">
          Plus tard
        </button>
      </div>
    </div>
  );
}
