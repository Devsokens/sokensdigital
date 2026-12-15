"use client";

import { Children, useCallback, useEffect, useRef, useState, type ReactNode } from "react";

const AUTO_MS = 4200;
const RESUME_AFTER_MS = 6000;
const BEHIND = 3; // cartes visibles en arrière-plan

/** Jeu de cartes semi-automatique : la carte suivante arrive par la droite
 * et passe devant la précédente ; les cartes déjà vues restent empilées
 * derrière, décalées, réduites et floutées. Défilement automatique, avec
 * pause au survol / focus ; flèches, points et glissement au doigt ou à la
 * souris pour piloter à la main (le défilement reprend ensuite). */
export function ProjectDeck({ children, cardWidth = 420, cardHeight = 520 }: { children: ReactNode; cardWidth?: number; cardHeight?: number }) {
  const cards = Children.toArray(children);
  const n = cards.length;
  const [active, setActive] = useState(0);
  const [hover, setHover] = useState(false);
  const pausedUntil = useRef(0);
  const drag = useRef<{ x: number; moved: boolean } | null>(null);
  const justDragged = useRef(false);

  const go = useCallback(
    (delta: number, manual = true) => {
      if (n < 2) return;
      if (manual) pausedUntil.current = Date.now() + RESUME_AFTER_MS;
      setActive((a) => (a + delta + n) % n);
    },
    [n],
  );

  useEffect(() => {
    if (n < 2) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const t = window.setInterval(() => {
      if (hover || document.visibilityState !== "visible" || Date.now() < pausedUntil.current) return;
      go(1, false);
    }, AUTO_MS);
    return () => window.clearInterval(t);
  }, [n, hover, go]);

  if (n === 0) return null;

  return (
    <div
      role="region"
      aria-roledescription="carrousel"
      aria-label="Projets"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setHover(true)}
      onBlur={() => setHover(false)}
      onKeyDown={(e) => {
        if (e.key === "ArrowRight") go(1);
        if (e.key === "ArrowLeft") go(-1);
      }}
      style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: "28px" }}
    >
      <div
        onPointerDown={(e) => {
          drag.current = { x: e.clientX, moved: false };
        }}
        onPointerUp={(e) => {
          const d = drag.current;
          drag.current = null;
          if (!d) return;
          justDragged.current = d.moved;
          const dx = e.clientX - d.x;
          if (Math.abs(dx) > 40) go(dx < 0 ? 1 : -1);
        }}
        onClickCapture={(e) => {
          // Un glissement ne doit pas ouvrir le projet.
          if (justDragged.current) e.preventDefault();
          justDragged.current = false;
        }}
        onPointerMove={(e) => {
          if (drag.current && Math.abs(e.clientX - drag.current.x) > 8) drag.current.moved = true;
        }}
        style={{ position: "relative", width: `min(${cardWidth}px, 86vw)`, height: `${cardHeight}px`, touchAction: "pan-y", userSelect: "none" }}
      >
        {cards.map((card, i) => {
          // k = 0 : carte de devant ; 1..BEHIND : cartes précédentes (derrière) ;
          // n-1 : carte suivante, en attente à droite.
          const k = (active - i + n) % n;
          const next = n > 2 && k === n - 1;
          const shown = k <= BEHIND;
          const transform = next
            ? "translateX(115%) rotate(6deg) scale(1)"
            : `translateX(${-k * 34}px) translateY(${k * 10}px) scale(${1 - k * 0.07}) rotate(${-k * 2.5}deg)`;
          return (
            <div
              key={i}
              aria-hidden={k !== 0 || undefined}
              inert={k !== 0 || undefined}
              style={{
                position: "absolute",
                inset: 0,
                transform,
                transformOrigin: "50% 100%",
                zIndex: next ? 0 : n - k,
                opacity: next ? 0 : shown ? 1 - k * 0.18 : 0,
                filter: k > 0 && !next ? `blur(${k * 1.6}px) brightness(${1 - k * 0.15})` : "none",
                transition: "transform 700ms cubic-bezier(.2,.8,.2,1), opacity 600ms ease, filter 600ms ease",
                pointerEvents: k === 0 ? "auto" : "none",
              }}
            >
              {card}
            </div>
          );
        })}
      </div>
      {n > 1 && (
        <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
          <DeckButton label="Projet précédent" onClick={() => go(-1)} flip />
          <div style={{ display: "flex", gap: "8px" }}>
            {cards.map((_, i) => (
              <button
                key={i}
                type="button"
                aria-label={`Projet ${i + 1}`}
                aria-current={i === active || undefined}
                onClick={() => {
                  pausedUntil.current = Date.now() + RESUME_AFTER_MS;
                  setActive(i);
                }}
                style={{ width: i === active ? "22px" : "8px", height: "8px", borderRadius: "999px", border: 0, padding: 0, cursor: "pointer", background: i === active ? "oklch(var(--sd-primary-hi))" : "rgba(255,255,255,0.22)", transition: "width 300ms ease" }}
              />
            ))}
          </div>
          <DeckButton label="Projet suivant" onClick={() => go(1)} />
        </div>
      )}
    </div>
  );
}

function DeckButton({ label, onClick, flip }: { label: string; onClick: () => void; flip?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      style={{ width: "40px", height: "40px", borderRadius: "999px", border: "1px solid rgba(255,255,255,0.14)", background: "oklch(var(--sd-card))", color: "oklch(var(--sd-fg))", display: "inline-flex", alignItems: "center", justifyContent: "center", cursor: "pointer" }}
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ transform: flip ? "scaleX(-1)" : undefined }}>
        <path d="M5 12h14M13 6l6 6-6 6" />
      </svg>
    </button>
  );
}
