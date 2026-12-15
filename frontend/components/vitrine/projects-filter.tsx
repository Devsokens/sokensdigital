"use client";

import { Children, useState, type ReactNode } from "react";

const TABS = [
  { key: "ALL", label: "Tous les projets" },
  { key: "WEB", label: "Web et logiciel" },
  { key: "COMMUNICATION", label: "Communication digitale" },
] as const;

/** Filtre de la page Projets par type (affiché seulement si les deux types
 * sont présents). `kinds[i]` : type de la i-ème carte passée en enfant. */
export function ProjectsFilter({ kinds, children }: { kinds: string[]; children: ReactNode }) {
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("ALL");
  const items = Children.toArray(children);
  const both = kinds.includes("WEB") && kinds.includes("COMMUNICATION");
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "24px" }}>
      {both && (
        <div role="tablist" aria-label="Type de projet" style={{ display: "flex", flexWrap: "wrap", gap: "8px" }}>
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              role="tab"
              aria-selected={tab === t.key}
              onClick={() => setTab(t.key)}
              style={{ padding: "8px 16px", borderRadius: "999px", cursor: "pointer", fontSize: "14px", fontWeight: 500, border: tab === t.key ? "1px solid transparent" : "1px solid rgba(255,255,255,0.14)", background: tab === t.key ? "oklch(var(--sd-primary))" : "transparent", color: tab === t.key ? "oklch(var(--sd-on-primary))" : "oklch(var(--sd-fg-2))" }}
            >
              {t.label}
            </button>
          ))}
        </div>
      )}
      {items.filter((_, i) => tab === "ALL" || kinds[i] === tab)}
    </div>
  );
}
