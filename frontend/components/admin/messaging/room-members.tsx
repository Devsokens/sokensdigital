"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, Search, UserMinus, UserPlus, X } from "lucide-react";
import { apiFetch } from "@/lib/api/client";
import { listProfiles } from "@/lib/firebase/profile";
import type { Profile } from "@/lib/firebase/types";
import { cn } from "@/lib/utils";

/* Membres d'un salon : liste visible par tout membre ; ajout et retrait de
 * membres par le Responsable des Opérations ou le Gérant (le serveur le
 * vérifie — `can_manage`). */

interface RoomMember {
  uid: string;
  name: string;
  email: string;
  source: string;
  department: string;
}

interface MembersResponse {
  room_type: string;
  can_manage: boolean;
  members: RoomMember[];
}

const url = (roomId: string) => `/api/v1/chat/rooms/${encodeURIComponent(roomId)}/members/`;

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return `${parts[0]?.[0] ?? ""}${parts[1]?.[0] ?? ""}`.toUpperCase() || "?";
}

export function RoomMembersPanel({ roomId, roomName, onClose }: { roomId: string; roomName: string; onClose: () => void }) {
  const [data, setData] = useState<MembersResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [profiles, setProfiles] = useState<(Profile & { uid: string })[] | null>(null);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    apiFetch<MembersResponse>(url(roomId))
      .then((res) => alive && setData(res))
      .catch(() => alive && setError("Impossible de charger les membres."));
    return () => {
      alive = false;
    };
  }, [roomId]);

  useEffect(() => {
    if (adding && profiles === null) listProfiles().then(setProfiles).catch(() => setProfiles([]));
  }, [adding, profiles]);

  const memberUids = useMemo(() => new Set((data?.members ?? []).map((m) => m.uid)), [data]);
  const candidates = (profiles ?? [])
    .filter((p) => !memberUids.has(p.uid))
    .filter((p) => `${p.firstName} ${p.lastName} ${p.email}`.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => `${a.firstName} ${a.lastName}`.localeCompare(`${b.firstName} ${b.lastName}`));

  async function change(uid: string, method: "POST" | "DELETE") {
    setBusy(uid);
    setError(null);
    try {
      const res = await apiFetch<MembersResponse>(url(roomId), {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uids: [uid] }),
      });
      setData(res);
    } catch {
      setError(method === "POST" ? "Ajout impossible." : "Retrait impossible.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="wa fixed inset-0 z-[70] flex items-end justify-center bg-black/40 sm:items-center" onClick={onClose}>
      <div
        className="flex max-h-[85dvh] w-full max-w-md flex-col overflow-hidden rounded-t-2xl bg-(--wa-surface) shadow-xl sm:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-center gap-3 bg-(--wa-accent) px-4 py-3 text-white">
          <button type="button" onClick={onClose} aria-label="Fermer" className="flex size-8 items-center justify-center rounded-full hover:bg-white/10">
            <X className="size-5" />
          </button>
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium">{adding ? "Ajouter des membres" : "Membres"}</p>
            <p className="truncate text-xs text-white/80">{roomName}{data ? ` · ${data.members.length} membre${data.members.length > 1 ? "s" : ""}` : ""}</p>
          </div>
          {data?.can_manage && (
            <button
              type="button"
              onClick={() => setAdding((v) => !v)}
              className="flex items-center gap-1.5 rounded-full bg-white/15 px-3 py-1.5 text-xs font-medium hover:bg-white/25"
            >
              {adding ? "Voir les membres" : <><UserPlus className="size-4" /> Ajouter</>}
            </button>
          )}
        </header>

        {error && <p className="px-4 pt-2 text-xs text-red-600">{error}</p>}

        {adding ? (
          <>
            <div className="p-2">
              <label className="flex items-center gap-3 rounded-lg bg-(--wa-panel) px-3 py-2">
                <Search className="size-4 shrink-0 text-(--wa-icon)" />
                <input
                  autoFocus
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Rechercher un collègue"
                  className="w-full bg-transparent text-sm text-(--wa-text) outline-none placeholder:text-(--wa-muted)"
                />
              </label>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {profiles === null && <Loader2 className="mx-auto my-6 size-5 animate-spin text-(--wa-muted)" />}
              {profiles !== null && candidates.length === 0 && <p className="px-6 py-8 text-center text-sm text-(--wa-muted)">Aucun collègue à ajouter.</p>}
              {candidates.map((p) => {
                const name = `${p.firstName} ${p.lastName}`.trim() || p.email;
                return (
                  <div key={p.uid} className="flex items-center gap-3 px-3 hover:bg-(--wa-hover)">
                    <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-(--wa-avatar) text-xs font-semibold text-(--wa-icon)">{initials(name)}</span>
                    <span className="min-w-0 flex-1 border-b border-(--wa-divider) py-2.5">
                      <span className="block truncate text-[15px] text-(--wa-text)">{name}</span>
                      <span className="block truncate text-xs text-(--wa-muted)">{p.email}</span>
                    </span>
                    <button
                      type="button"
                      disabled={busy !== null}
                      onClick={() => change(p.uid, "POST")}
                      className="flex items-center gap-1 rounded-full border border-(--wa-accent) px-3 py-1 text-xs font-medium text-(--wa-accent) hover:bg-(--wa-chip) disabled:opacity-50"
                    >
                      {busy === p.uid ? <Loader2 className="size-3.5 animate-spin" /> : <UserPlus className="size-3.5" />} Ajouter
                    </button>
                  </div>
                );
              })}
            </div>
          </>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto py-1">
            {!data && !error && <Loader2 className="mx-auto my-6 size-5 animate-spin text-(--wa-muted)" />}
            {data?.members.map((m) => (
              <div key={m.uid} className="flex items-center gap-3 px-3">
                <span className="flex size-10 shrink-0 items-center justify-center rounded-full bg-(--wa-avatar) text-xs font-semibold text-(--wa-icon)">{initials(m.name)}</span>
                <span className="min-w-0 flex-1 border-b border-(--wa-divider) py-2.5">
                  <span className="block truncate text-[15px] text-(--wa-text)">{m.name}</span>
                  <span className="block truncate text-xs text-(--wa-muted)">{m.department || m.email}</span>
                </span>
                <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium", m.source === "ajouté" ? "bg-(--wa-chip) text-(--wa-accent)" : "bg-(--wa-panel) text-(--wa-muted)")}>
                  {m.source}
                </span>
                {data.can_manage && m.source === "ajouté" && (
                  <button
                    type="button"
                    disabled={busy !== null}
                    onClick={() => change(m.uid, "DELETE")}
                    aria-label={`Retirer ${m.name}`}
                    title="Retirer du salon"
                    className="flex size-8 items-center justify-center rounded-full text-(--wa-icon) hover:bg-(--wa-hover) hover:text-red-600 disabled:opacity-50"
                  >
                    {busy === m.uid ? <Loader2 className="size-4 animate-spin" /> : <UserMinus className="size-4" />}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
