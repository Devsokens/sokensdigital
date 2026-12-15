"use client";

import { useEffect, useRef, type RefObject } from "react";

/** Vrai tant que l'élément est (au moins en partie) à l'écran et l'onglet
 * visible. Lu dans les minuteurs des animations de la vitrine pour les
 * mettre en pause hors écran : pas de travail (rendu, décodage d'images)
 * pour une section que personne ne regarde. Renvoie une ref (pas d'état) :
 * aucun rendu supplémentaire. */
export function useOnScreen(target: RefObject<Element | null>): RefObject<boolean> {
  const visible = useRef(true);
  useEffect(() => {
    const el = target.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => {
      visible.current = entry.isIntersecting;
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [target]);
  return visible;
}

export function isActive(visible: RefObject<boolean>) {
  return visible.current && document.visibilityState === "visible";
}
