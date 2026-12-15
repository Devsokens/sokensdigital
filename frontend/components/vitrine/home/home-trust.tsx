"use client";

import { useEffect, useRef } from "react";
import { str, type Section } from "../cms";
import { AddItem, Editable, ItemTools, useEditor } from "../editable";
import { FONT_DISPLAY } from "../ui";

/** Bandeau des logos partenaires sous le hero : logos clients du CMS
 * (en couleur). Boîtes de taille identique, centrées sur une ligne ; on
 * passe à la ligne seulement quand ils ne tiennent plus (beaucoup de logos,
 * petit écran). Sur le site, un client sans logo affiche
 * son nom (contenu par défaut) ou rien ; dans l'éditeur, il affiche un
 * emplacement « Ajouter le logo », et le nom se modifie sous chaque logo.
 * Pas de libellé visible ; le titre de la section sert d'intitulé accessible.
 * Sur le site : défilement horizontal semi-automatique — les logos défilent
 * seuls en boucle, le visiteur peut faire glisser (souris, doigt, molette) ;
 * le défilement se met en pause au survol ou au toucher et reprend ensuite. */
export function HomeTrust({ section }: { section: Section }) {
  const editor = useEditor();
  const partners = section.items.map((item) => ({ name: str(item, "name").trim(), logo: str(item, "logo_url") }));

  return (
    <section aria-label={section.title} style={{ borderTop: "1px solid rgba(255,255,255,0.06)", borderBottom: "1px solid rgba(255,255,255,0.06)", background: "oklch(var(--sd-bg-deep))" }}>
      {!editor ? (
        <LogoMarquee partners={partners.filter((p) => p.logo || p.name)} />
      ) : (
      <div style={{ maxWidth: "1240px", margin: "0 auto", padding: "30px clamp(20px, 4vw, 40px)", display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "center", gap: "24px clamp(28px, 4vw, 56px)" }}>
        {partners.map((partner, i) => {
          if (!editor && !partner.logo && !partner.name) return null;
          const hint = `Logo de ${partner.name || "ce client"} (fond transparent de préférence).`;
          return (
            <span key={i} style={{ position: "relative", display: "inline-flex", flexDirection: "column", alignItems: "center", gap: "6px" }}>
              <ItemTools section={section} index={i} />
              {partner.logo ? (
                <Editable section={section} path={{ scope: "item", index: i, key: "logo_url" }} kind="image" value={partner.logo} hint={hint}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img className="sd-logo" src={partner.logo} alt={partner.name} loading="lazy" decoding="async" style={{ display: "block", height: "clamp(48px, 6vw, 76px)", width: "clamp(120px, 15vw, 200px)", objectFit: "contain" }} />
                </Editable>
              ) : editor ? (
                <Editable section={section} path={{ scope: "item", index: i, key: "logo_url" }} kind="image" value="" hint={hint}>
                  <span style={{ height: "48px", padding: "0 18px", borderRadius: "10px", border: "1.5px dashed oklch(var(--sd-primary) / 0.5)", background: "oklch(var(--sd-primary) / 0.05)", color: "oklch(var(--sd-primary-hi))", display: "inline-flex", alignItems: "center", gap: "8px", fontSize: "13.5px", fontWeight: 500 }}>
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <rect x="3" y="4" width="18" height="16" rx="2" />
                      <circle cx="9" cy="10" r="2" />
                      <path d="m21 16-5-5-9 9" />
                    </svg>
                    Ajouter le logo
                  </span>
                </Editable>
              ) : (
                <span style={{ fontFamily: FONT_DISPLAY, fontWeight: 700, fontSize: "21px", letterSpacing: "0.06em", color: "oklch(var(--sd-fg-logo))" }}>{partner.name}</span>
              )}
              {editor && (
                <Editable section={section} path={{ scope: "item", index: i, key: "name" }} value={partner.name} hint="Nom du client, lu par les lecteurs d'écran à la place du logo.">
                  <span style={{ fontSize: "12px", color: "oklch(var(--sd-fg-4))" }}>{partner.name || "Nommer ce client"}</span>
                </Editable>
              )}
            </span>
          );
        })}
        <AddItem section={section} template={{ name: "", logo_url: "" }} label="Ajouter un logo" />
      </div>
      )}
    </section>
  );
}

const SPEED_PX_PER_S = 40;
const RESUME_AFTER_MS = 2500;

function PartnerLogo({ partner }: { partner: { name: string; logo: string } }) {
  return partner.logo ? (
    // eslint-disable-next-line @next/next/no-img-element
    <img className="sd-logo" src={partner.logo} alt={partner.name} loading="lazy" decoding="async" draggable={false} style={{ display: "block", height: "clamp(48px, 6vw, 76px)", width: "clamp(120px, 15vw, 200px)", objectFit: "contain" }} />
  ) : (
    <span style={{ fontFamily: FONT_DISPLAY, fontWeight: 700, fontSize: "21px", letterSpacing: "0.06em", color: "oklch(var(--sd-fg-logo))", whiteSpace: "nowrap" }}>{partner.name}</span>
  );
}

/** Bande défilante : la liste est doublée pour boucler sans saut (quand on
 * dépasse la première moitié, on revient en arrière d'une moitié). */
function LogoMarquee({ partners }: { partners: { name: string; logo: string }[] }) {
  const trackRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = trackRef.current;
    if (!el || partners.length === 0) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let pausedUntil = 0;
    let hovering = false;
    let dragging: { x: number; left: number } | null = null;
    let pos = el.scrollLeft;
    let last = performance.now();
    let frame = 0;

    const wrap = () => {
      const half = el.scrollWidth / 2;
      if (half <= 0) return;
      if (el.scrollLeft >= half) el.scrollLeft -= half;
      else if (el.scrollLeft <= 0) el.scrollLeft += half;
      pos = el.scrollLeft;
    };
    const pause = () => { pausedUntil = performance.now() + RESUME_AFTER_MS; };

    const tick = (now: number) => {
      const dt = Math.min(now - last, 100);
      last = now;
      const fits = el.scrollWidth / 2 <= el.clientWidth;
      if (!reduced && !fits && !hovering && !dragging && now > pausedUntil) {
        pos += (SPEED_PX_PER_S * dt) / 1000;
        el.scrollLeft = pos;
        wrap();
      } else {
        pos = el.scrollLeft;
      }
      if (running) frame = requestAnimationFrame(tick);
    };
    // Boucle d'animation arrêtée hors écran ou onglet caché : aucun calcul
    // à 60 i/s pour une bande que personne ne voit.
    let running = false;
    let onScreen = false;
    const sync = () => {
      const want = onScreen && document.visibilityState === "visible";
      if (want && !running) {
        running = true;
        last = performance.now();
        frame = requestAnimationFrame(tick);
      } else if (!want && running) {
        running = false;
        cancelAnimationFrame(frame);
      }
    };
    const observer = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      sync();
    });
    observer.observe(el);
    document.addEventListener("visibilitychange", sync);

    const onEnter = () => { hovering = true; };
    const onLeave = () => { hovering = false; dragging = null; pause(); };
    const onDown = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") { pause(); return; } // le doigt fait défiler nativement
      dragging = { x: e.clientX, left: el.scrollLeft };
      el.style.cursor = "grabbing";
    };
    const onMove = (e: PointerEvent) => {
      if (!dragging) return;
      el.scrollLeft = dragging.left - (e.clientX - dragging.x);
      wrap();
    };
    const onUp = () => { dragging = null; el.style.cursor = "grab"; pause(); };
    const onUserScroll = () => { pause(); wrap(); };

    el.addEventListener("mouseenter", onEnter);
    el.addEventListener("mouseleave", onLeave);
    el.addEventListener("pointerdown", onDown);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    el.addEventListener("wheel", onUserScroll, { passive: true });
    el.addEventListener("touchmove", onUserScroll, { passive: true });
    return () => {
      running = false;
      cancelAnimationFrame(frame);
      observer.disconnect();
      document.removeEventListener("visibilitychange", sync);
      el.removeEventListener("mouseenter", onEnter);
      el.removeEventListener("mouseleave", onLeave);
      el.removeEventListener("pointerdown", onDown);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      el.removeEventListener("wheel", onUserScroll);
      el.removeEventListener("touchmove", onUserScroll);
    };
  }, [partners.length]);

  if (partners.length === 0) return null;
  const gap = "clamp(28px, 4vw, 56px)";
  return (
    <div
      ref={trackRef}
      className="sd-logo-marquee"
      style={{
        overflowX: "auto",
        scrollbarWidth: "none",
        cursor: "grab",
        padding: "30px 0",
        maskImage: "linear-gradient(to right, transparent, #000 8%, #000 92%, transparent)",
        WebkitMaskImage: "linear-gradient(to right, transparent, #000 8%, #000 92%, transparent)",
      }}
    >
      <div style={{ display: "flex", width: "max-content", alignItems: "center", gap, paddingInline: `calc(${gap} / 2)` }}>
        {[0, 1].map((copy) =>
          partners.map((partner, i) => (
            <span key={`${copy}-${i}`} aria-hidden={copy === 1 || undefined} style={{ flex: "none", display: "inline-flex", alignItems: "center" }}>
              <PartnerLogo partner={partner} />
            </span>
          )),
        )}
      </div>
    </div>
  );
}
