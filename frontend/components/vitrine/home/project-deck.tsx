"use client";

import { Children, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { isActive, useOnScreen } from "../use-on-screen";

const AUTO_MS = 4200;
const RESUME_AFTER_MS = 6000;
const BEHIND = 3; // cartes visibles en arrière-plan

/** Jeu de cartes semi-automatique : la carte suivante arrive par la droite
 * et passe devant la précédente ; les cartes déjà vues restent empilées
 * derrière, décalées, réduites et floutées. Défilement automatique, avec
 * pause au survol / focus ; flèches, points et glissement au doigt ou à la
 * souris, ou geste horizontal du pavé tactile / molette, pour piloter à la
 * main (le défilement reprend ensuite). Pas de boutons. */
export function ProjectDeck({ children, cardWidth = 760, cardHeight = 600 }: { children: ReactNode; cardWidth?: number; cardHeight?: number }) {
  const cards = Children.toArray(children);
  const n = cards.length;
  const [active, setActive] = useState(0);
  const [hover, setHover] = useState(false);
  const pausedUntil = useRef(0);
  const drag = useRef<{ x: number; moved: boolean } | null>(null);
  const justDragged = useRef(false);
  const lastWheel = useRef(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const onScreen = useOnScreen(rootRef);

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
      if (hover || !isActive(onScreen) || Date.now() < pausedUntil.current) return;
      go(1, false);
    }, AUTO_MS);
    return () => window.clearInterval(t);
  }, [n, hover, go, onScreen]);

  if (n === 0) return null;

  return (
    <div
      ref={rootRef}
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
      style={{ display: "flex", justifyContent: "center" }}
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
        onWheel={(e) => {
          // Geste horizontal uniquement : le défilement vertical de la page reste libre.
          if (Math.abs(e.deltaX) < 30 || Math.abs(e.deltaX) < Math.abs(e.deltaY)) return;
          const now = Date.now();
          if (now - lastWheel.current < 650) return;
          lastWheel.current = now;
          go(e.deltaX > 0 ? 1 : -1);
        }}
        onPointerMove={(e) => {
          if (drag.current && Math.abs(e.clientX - drag.current.x) > 8) drag.current.moved = true;
        }}
        style={{ position: "relative", width: `min(${cardWidth}px, 92vw)`, height: `min(${cardHeight}px, calc(92vw * 0.62 + 150px))`, touchAction: "pan-y", userSelect: "none", cursor: "grab" }}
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
    </div>
  );
}
