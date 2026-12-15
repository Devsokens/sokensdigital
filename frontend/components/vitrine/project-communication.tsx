import type { CSSProperties, ReactNode } from "react";
import type { Project } from "@/lib/projects/types";
import { frenchSpacing } from "./cms";
import { Editable } from "./editable";
import { FONT_DISPLAY, FONT_MONO } from "./ui";

/* Rubriques propres à un projet de communication digitale (fiche publique
 * /projects/<slug> et éditeur visuel) : réseaux gérés, formule, objectifs,
 * cible, ligne éditoriale, rythme, types de contenus, livrables et
 * publications phares. Champs modifiables au clic : clés « comm.<champ> ». */

const LABEL: CSSProperties = { fontFamily: FONT_MONO, fontSize: "12px", letterSpacing: "0.1em", textTransform: "uppercase", color: "oklch(var(--sd-primary-hi))" };
const CARD: CSSProperties = { padding: "24px", borderRadius: "20px", border: "1px solid rgba(255,255,255,0.08)", background: "rgba(255,255,255,0.02)", display: "flex", flexDirection: "column", gap: "12px", minWidth: 0 };
const MUTED: CSSProperties = { fontSize: "14px", color: "oklch(var(--sd-fg-4))" };
const TEXT: CSSProperties = { margin: 0, fontSize: "15.5px", lineHeight: 1.65, color: "oklch(var(--sd-fg-2))", textWrap: "pretty" };

// Couleur de marque des réseaux les plus courants (pastille).
const NETWORK_COLORS: Record<string, string> = {
  facebook: "#1877F2",
  instagram: "#E1306C",
  linkedin: "#0A66C2",
  tiktok: "#25F4EE",
  youtube: "#FF0000",
  x: "#e7e9ea",
  twitter: "#1DA1F2",
  whatsapp: "#25D366",
  snapchat: "#FFFC00",
  pinterest: "#E60023",
  threads: "#e7e9ea",
};

function networkColor(name: string) {
  return NETWORK_COLORS[name.trim().toLowerCase()] ?? "oklch(var(--sd-primary-hi))";
}

function splitLine(line: string, parts: number) {
  const cells = line.split("|").map((c) => c.trim());
  while (cells.length < parts) cells.push("");
  return cells;
}

function Block({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={CARD}>
      <span style={LABEL}>{label}</span>
      {children}
    </div>
  );
}

export function ProjectCommunication({ project, editing = false }: { project: Project; editing?: boolean }) {
  const c = project.communication ?? {};
  const networks = c.networks ?? [];
  const objectives = c.objectives ?? [];
  const contentTypes = c.content_types ?? [];
  const deliverables = (c.deliverables ?? []).map((l) => splitLine(l, 2)).filter(([v]) => v);
  // Liens http(s) uniquement (pas de « javascript: » ni autre schéma).
  const posts = (c.posts ?? [])
    .map((l) => splitLine(l, 3))
    .map(([network, url, caption]) => [network, /^https?:\/\//i.test(url) ? url : "", caption])
    .filter(([, url, caption]) => url || caption);
  const show = (has: boolean) => has || editing;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "16px" }}>
      {show(networks.length > 0 || Boolean(c.formula)) && (
        <div className="sd-rv" style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "12px 16px" }}>
          <span style={LABEL}>Réseaux gérés</span>
          <Editable path={{ scope: "project", key: "comm.networks" }} kind="list" value={networks} hint="Un réseau par ligne (Facebook, Instagram, LinkedIn, TikTok, YouTube, X…).">
            <span style={{ display: "inline-flex", flexWrap: "wrap", gap: "8px" }}>
              {networks.length ? (
                networks.map((n) => (
                  <span key={n} style={{ display: "inline-flex", alignItems: "center", gap: "8px", padding: "7px 14px 7px 12px", borderRadius: "999px", border: "1px solid rgba(255,255,255,0.12)", background: "rgba(255,255,255,0.03)", fontSize: "14px", color: "oklch(var(--sd-fg))" }}>
                    <span aria-hidden="true" style={{ width: "9px", height: "9px", borderRadius: "999px", background: networkColor(n) }} />
                    {n}
                  </span>
                ))
              ) : (
                <span style={MUTED}>Ajouter les réseaux gérés</span>
              )}
            </span>
          </Editable>
          {(c.formula || editing) && (
            <span style={{ padding: "7px 14px", borderRadius: "999px", background: "oklch(var(--sd-primary) / 0.12)", color: "oklch(var(--sd-primary-hi))", fontSize: "14px", fontWeight: 500 }}>
              Formule :{" "}
              <Editable path={{ scope: "project", key: "comm.formula" }} value={c.formula ?? ""} hint="Formule d'accompagnement (ex. : Pro — mensuel) ou type de mission (campagne, lancement…).">
                {c.formula || "à préciser"}
              </Editable>
            </span>
          )}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "16px" }}>
        {show(objectives.length > 0) && (
          <Block label="Objectifs">
            <Editable path={{ scope: "project", key: "comm.objectives" }} kind="list" value={objectives} hint="Un objectif par ligne (notoriété, génération de contacts, trafic vers le site…).">
              {objectives.length ? (
                <ul style={{ margin: 0, paddingLeft: "18px", display: "flex", flexDirection: "column", gap: "6px", ...TEXT }}>
                  {objectives.map((o) => (
                    <li key={o}>{frenchSpacing(o)}</li>
                  ))}
                </ul>
              ) : (
                <span style={MUTED}>Ajouter les objectifs</span>
              )}
            </Editable>
          </Block>
        )}
        {show(Boolean(c.target)) && (
          <Block label="Cible">
            <p style={TEXT}>
              <Editable path={{ scope: "project", key: "comm.target" }} kind="textarea" value={c.target ?? ""} hint="Public visé (âge, profil, zone géographique…)." placeholder="Décrire la cible">
                {frenchSpacing(c.target ?? "")}
              </Editable>
            </p>
          </Block>
        )}
        {show(Boolean(c.editorial_line)) && (
          <Block label="Ligne éditoriale">
            <p style={TEXT}>
              <Editable path={{ scope: "project", key: "comm.editorial_line" }} kind="textarea" value={c.editorial_line ?? ""} hint="Ton, angles, thématiques et identité visuelle retenus." placeholder="Décrire la ligne éditoriale">
                {frenchSpacing(c.editorial_line ?? "")}
              </Editable>
            </p>
          </Block>
        )}
        {show(Boolean(c.frequency) || contentTypes.length > 0) && (
          <Block label="Rythme et contenus">
            <p style={TEXT}>
              <Editable path={{ scope: "project", key: "comm.frequency" }} value={c.frequency ?? ""} hint="Rythme de publication (ex. : 3 publications par semaine)." placeholder="Rythme de publication">
                {c.frequency || (editing ? "Rythme de publication" : "")}
              </Editable>
            </p>
            <Editable path={{ scope: "project", key: "comm.content_types" }} kind="list" value={contentTypes} hint="Un type de contenu par ligne (visuels, vidéos courtes, carrousels, stories, articles…).">
              <span style={{ display: "inline-flex", flexWrap: "wrap", gap: "6px" }}>
                {contentTypes.length ? (
                  contentTypes.map((t) => (
                    <span key={t} style={{ padding: "4px 11px", borderRadius: "999px", border: "1px solid rgba(255,255,255,0.12)", fontSize: "13px", color: "oklch(var(--sd-fg-2))" }}>
                      {t}
                    </span>
                  ))
                ) : (
                  <span style={MUTED}>Ajouter les types de contenus</span>
                )}
              </span>
            </Editable>
          </Block>
        )}
      </div>

      {show(deliverables.length > 0) && (
        <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <span style={LABEL}>Livrables produits</span>
          <Editable path={{ scope: "project", key: "comm.deliverables" }} kind="list" value={c.deliverables ?? []} hint="Un livrable par ligne, sous la forme « quantité | libellé » (ex. : 48 | publications, 6 | vidéos).">
            <div style={{ display: "flex", flexWrap: "wrap", gap: "12px" }}>
              {deliverables.length ? (
                deliverables.map(([value, label]) => (
                  <div key={value + label} style={{ flex: "1 1 150px", padding: "18px 20px", borderRadius: "16px", border: "1px solid rgba(255,255,255,0.08)", background: "rgba(255,255,255,0.02)" }}>
                    <span style={{ display: "block", fontFamily: FONT_DISPLAY, fontWeight: 600, fontSize: "30px", lineHeight: 1.1, letterSpacing: "-0.03em" }}>{value}</span>
                    <span style={{ fontSize: "14px", color: "oklch(var(--sd-fg-3))" }}>{label}</span>
                  </div>
                ))
              ) : (
                <span style={MUTED}>Ajouter les livrables (publications, vidéos, campagnes…)</span>
              )}
            </div>
          </Editable>
        </div>
      )}

      {show(posts.length > 0) && (
        <div style={{ display: "flex", flexDirection: "column", gap: "12px" }}>
          <span style={LABEL}>Publications phares</span>
          <Editable path={{ scope: "project", key: "comm.posts" }} kind="list" value={c.posts ?? []} hint="Une publication par ligne : « réseau | lien de la publication | légende courte ».">
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: "12px" }}>
              {posts.length ? (
                posts.map(([network, url, caption], i) => {
                  const body = (
                    <>
                      <span style={{ display: "inline-flex", alignItems: "center", gap: "8px", fontSize: "13px", fontWeight: 600, color: "oklch(var(--sd-fg))" }}>
                        <span aria-hidden="true" style={{ width: "9px", height: "9px", borderRadius: "999px", background: networkColor(network) }} />
                        {network || "Publication"}
                      </span>
                      {caption && <span style={{ fontSize: "14.5px", lineHeight: 1.5, color: "oklch(var(--sd-fg-2))" }}>{frenchSpacing(caption)}</span>}
                      {url && <span style={{ marginTop: "auto", fontSize: "13.5px", fontWeight: 500, color: "oklch(var(--sd-primary-hi))" }}>Voir la publication ↗</span>}
                    </>
                  );
                  const style: CSSProperties = { ...CARD, padding: "18px 20px", gap: "8px", color: "inherit", textDecoration: "none" };
                  return url ? (
                    <a key={i} href={url} target="_blank" rel="noopener noreferrer" className="sd-spot" style={style}>
                      {body}
                    </a>
                  ) : (
                    <div key={i} style={style}>
                      {body}
                    </div>
                  );
                })
              ) : (
                <span style={MUTED}>Ajouter des publications phares</span>
              )}
            </div>
          </Editable>
        </div>
      )}
    </div>
  );
}
