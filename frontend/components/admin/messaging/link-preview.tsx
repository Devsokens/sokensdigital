"use client";

import { useEffect, useState } from "react";
import { ExternalLink, Globe, Loader2, X } from "lucide-react";
import { apiFetch } from "@/lib/api/client";
import { getChatAttachmentLink } from "@/lib/api/upload";
import { cn } from "@/lib/utils";

/* Liens de la messagerie : cliquables (http, https, www.) et prévisualisés
 * (titre, description, image, site), y compris TikTok, Facebook, Instagram,
 * YouTube, X… L'aperçu est calculé par le serveur (GET /api/v1/chat/
 * link-preview/, protégé contre les adresses internes) et gardé en mémoire. */

export interface LinkPreviewData {
  url: string;
  site: string;
  platform?: string;
  title: string;
  description: string;
  image: string;
}

const URL_RE = /((?:https?:\/\/|www\.)[^\s<>"']+[^\s<>"'.,;:!?)\]}])/gi;

export function normalizeUrl(raw: string) {
  return raw.startsWith("www.") ? `https://${raw}` : raw;
}

export function firstUrl(text: string): string | null {
  const match = (text || "").match(URL_RE);
  return match ? normalizeUrl(match[0]) : null;
}

/** Texte avec ses liens cliquables (ouverts dans un nouvel onglet). */
export function Linkified({ text, className }: { text: string; className?: string }) {
  const parts = (text || "").split(URL_RE);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <a
            key={i}
            href={normalizeUrl(part)}
            target="_blank"
            rel="noopener noreferrer"
            className={cn("break-all text-sky-600 underline decoration-sky-600/40 underline-offset-2 hover:decoration-sky-600 dark:text-sky-400", className)}
          >
            {part}
          </a>
        ) : (
          <span key={i}>{part}</span>
        ),
      )}
    </>
  );
}

const cache = new Map<string, Promise<LinkPreviewData | null>>();

export function fetchLinkPreview(url: string): Promise<LinkPreviewData | null> {
  if (!cache.has(url)) {
    cache.set(
      url,
      apiFetch<LinkPreviewData>(`/api/v1/chat/link-preview/?url=${encodeURIComponent(url)}`).catch(() => null),
    );
  }
  return cache.get(url)!;
}

function hostOf(url: string) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

/** Carte d'aperçu d'un lien (dans une bulle ou au-dessus de la saisie). */
export function LinkPreviewCard({
  url, tone = "in", onDismiss,
}: { url: string; tone?: "in" | "out" | "composer"; onDismiss?: () => void }) {
  const [state, setState] = useState<{ url: string; data: LinkPreviewData | null; done: boolean }>({ url, data: null, done: false });

  useEffect(() => {
    let alive = true;
    fetchLinkPreview(url).then((data) => {
      if (alive) setState({ url, data, done: true });
    });
    return () => {
      alive = false;
    };
  }, [url]);

  const current = state.url === url ? state : { url, data: null, done: false };
  const data = current.data;
  const title = data?.title || data?.platform || hostOf(url);
  const site = data?.platform || data?.site || hostOf(url);

  return (
    <div
      className={cn(
        "relative mb-1 overflow-hidden rounded-md border-l-4 border-(--wa-accent)",
        tone === "out" ? "bg-(--wa-out-inner)" : tone === "in" ? "bg-(--wa-in-inner)" : "bg-(--wa-surface) shadow-sm",
      )}
    >
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Retirer l'aperçu"
          className="absolute top-1.5 right-1.5 z-10 flex size-6 items-center justify-center rounded-full bg-black/40 text-white hover:bg-black/60"
        >
          <X className="size-3.5" />
        </button>
      )}
      <a href={data?.url || url} target="_blank" rel="noopener noreferrer" className="flex gap-2.5 p-2">
        {data?.image ? (
          // eslint-disable-next-line @next/next/no-img-element -- image du site lié, domaine inconnu à l'avance
          <img src={data.image} alt="" loading="lazy" referrerPolicy="no-referrer" className="size-16 shrink-0 rounded object-cover" />
        ) : (
          <span className="flex size-16 shrink-0 items-center justify-center rounded bg-black/5 text-(--wa-icon)">
            {current.done ? <Globe className="size-6" /> : <Loader2 className="size-5 animate-spin" />}
          </span>
        )}
        <span className="min-w-0 flex-1 pr-5">
          <span className="line-clamp-2 text-[13px] font-medium text-(--wa-text)">{title}</span>
          {data?.description && <span className="mt-0.5 line-clamp-2 text-xs text-(--wa-muted)">{data.description}</span>}
          <span className="mt-0.5 flex items-center gap-1 text-[11px] text-(--wa-muted)">
            <ExternalLink className="size-3" /> {site}
          </span>
        </span>
      </a>
    </div>
  );
}

/** Miniature d'une image jointe (lien signé frais) — clic : plein écran. */
export function AttachmentImage({ roomId, messageId, name, onOpen }: { roomId: string; messageId: string; name: string; onOpen: () => void }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getChatAttachmentLink(roomId, messageId)
      .then((url) => alive && setSrc(url))
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, [roomId, messageId]);

  if (failed) return null;
  return (
    <button type="button" onClick={onOpen} className="mb-1 block overflow-hidden rounded-md" aria-label={`Ouvrir ${name}`}>
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element -- lien signé temporaire du stockage privé
        <img src={src} alt={name} className="max-h-72 w-full max-w-[280px] object-cover" />
      ) : (
        <span className="flex h-40 w-[240px] items-center justify-center bg-black/5">
          <Loader2 className="size-5 animate-spin text-(--wa-icon)" />
        </span>
      )}
    </button>
  );
}
