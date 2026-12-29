"use client";

import { useEffect, useMemo, useState } from "react";
import { Ban, Crown, Loader2, MoreHorizontal, Pencil, ShieldCheck, Search, Trash2 } from "lucide-react";
import { listUsers, listDepartments, deactivateUser, deleteUserAccount, setUserGerant, setUserRcf } from "@/lib/api/hr";
import { useAuth } from "@/lib/auth/auth-context";
import { listProfiles } from "@/lib/firebase/profile";
import type { Department, UserBrief } from "@/lib/api/types";
import type { Profile } from "@/lib/firebase/types";
import { ROLE_LABELS, profileRoles, type AppRole } from "@/lib/firebase/types";
import { AddEmployeeSheet } from "@/components/admin/rh/add-employee-sheet";
import { UserEditModal } from "@/components/admin/rh/user-edit-modal";
import { Popover, PopoverTrigger, PopoverContent } from "@/components/ui/popover";
import { ConfirmModal } from "@/components/admin/confirm-modal";
import {
  ContextMenu,
  ContextMenuItem,
  ContextMenuLabel,
  ContextMenuSeparator,
} from "@/components/admin/context-menu";
import { useAutoRefresh } from "@/lib/admin/auto-refresh";

interface MergedUser {
  djangoId: string;
  firstName: string;
  lastName: string;
  name: string;
  email: string;
  avatarUrl: string | null;
  roles: AppRole[];
  departmentId: string | null;
  isGerant: boolean;
  isRcf: boolean;
}

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return `${parts[0]?.[0] ?? ""}${parts[1]?.[0] ?? ""}`.toUpperCase() || "?";
}

export function UserRoleList() {
  const [rows, setRows] = useState<MergedUser[] | null>(null);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  // Actions lancées depuis le clic droit (les modales vivent hors du menu).
  const [editing, setEditing] = useState<MergedUser | null>(null);
  const [toDelete, setToDelete] = useState<MergedUser | null>(null);

  useAutoRefresh(() => load());
  async function load() {
    try {
      const [usersRes, profiles, deptRes] = await Promise.all([
        listUsers(),
        listProfiles(),
        listDepartments(),
      ]);
      setDepartments(deptRes.results);

      const profileByEmail = new Map<string, Profile>(
        profiles.map((p) => [p.email.toLowerCase(), p])
      );
      const merged = usersRes.results.map((u: UserBrief) => {
        const profile = profileByEmail.get(u.email.toLowerCase());
        return {
          djangoId: u.id,
          firstName: u.first_name,
          lastName: u.last_name,
          name: `${u.first_name} ${u.last_name}`.trim(),
          email: u.email,
          avatarUrl: profile?.avatarUrl ?? u.avatar_url ?? null,
          roles: profileRoles(profile),
          departmentId: profile?.departmentId ?? null,
          isGerant: Boolean(u.is_gerant),
          isRcf: Boolean(u.is_rcf),
        };
      });
      setRows(merged);
    } catch {
      setError("Impossible de charger les utilisateurs.");
    }
  }

  useEffect(() => {
    load();
  }, []);

  const departmentNameById = useMemo(
    () => new Map(departments.map((d) => [d.id, d.name])),
    [departments]
  );

  const filtered = useMemo(() => {
    if (!rows) return [];
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((r) => `${r.name} ${r.email}`.toLowerCase().includes(q));
  }, [rows, search]);

  const unprovisionedCount = rows?.filter((r) => r.roles.length === 0).length ?? 0;

  // Action très critique (décision du 10/09/2026) : double confirmation
  // plutôt qu'une seule, contrairement aux suppressions courantes de
  // l'appli — perdre l'accès plateforme d'un collègue par un clic
  // accidentel n'a pas le même coût qu'un brouillon supprimé par erreur.
  // Désignation du gérant : réservée aux Super-Admins (l'API refuse les
  // autres et ne leur renvoie même pas le champ is_gerant).
  const { profile: me } = useAuth();
  const isSuperAdmin = profileRoles(me).includes("SUPER_ADMIN");

  async function handleToggleGerant(row: MergedUser) {
    const next = !row.isGerant;
    const message = next
      ? `Désigner ${row.name || row.email} comme gérant ? Il ou elle validera les besoins, demandes d'achat et devis fournisseur au palier Gérant.`
      : `Retirer le titre de gérant à ${row.name || row.email} ? Le palier Gérant reviendra aux Super-Admins.`;
    if (!confirm(message)) return;
    try {
      await setUserGerant(row.djangoId, next);
      load();
    } catch {
      alert("Impossible de modifier le gérant.");
    }
  }

  async function handleDeactivate(row: MergedUser) {
    if (!confirm(`Désactiver l'accès de ${row.name || row.email} ?`)) return;
    if (!confirm("Confirmer une seconde fois : cette personne perdra tout accès à la plateforme.")) return;
    try {
      await deactivateUser(row.djangoId);
      load();
    } catch {
      alert("Impossible de désactiver cet utilisateur.");
    }
  }

  // Supprimer le compte : connexion et rôles disparaissent, la fiche
  // employé reste (voir backend core/accounts.py). Super-Admin uniquement.
  /** Triple confirmation : deux validations, puis saisie de SUPPRIMER
   * dans la fenêtre (ConfirmModal). Super-Admin uniquement. */
  function askDeleteAccount(row: MergedUser) {
    const who = row.name || row.email;
    if (!confirm(`Retirer complètement ${who} de l'application ?`)) return;
    if (!confirm(`Deuxième confirmation : ${who} ne pourra plus se connecter, perd ses rôles, ses titres et sa place dans tous les projets. Action définitive. Continuer ?`)) return;
    setToDelete(row);
  }

  async function handleDeleteAccount(row: MergedUser) {
    await deleteUserAccount(row.djangoId);
    setRows((prev) => prev && prev.filter((r) => r.djangoId !== row.djangoId));
  }

  const myEmail = me?.email?.toLowerCase() ?? "";
  // Règle stricte : pas de modification des rôles d'un AUTRE Super-Admin.
  const canEditRoles = (row: MergedUser) =>
    isSuperAdmin && (!row.roles.includes("SUPER_ADMIN") || row.email.toLowerCase() === myEmail);
  // Postes uniques : une fois pourvus, l'option de nomination disparaît
  // (seul le titulaire garde « Retirer le titre »).
  const gerantTaken = rows?.some((r) => r.isGerant) ?? false;
  const rcfTaken = rows?.some((r) => r.isRcf) ?? false;
  const showGerant = (row: MergedUser) => isSuperAdmin && (row.isGerant || !gerantTaken);
  const showRcf = (row: MergedUser) => isSuperAdmin && (row.isRcf || !rcfTaken);

  async function handleToggleRcf(row: MergedUser) {
    const next = !row.isRcf;
    const message = next
      ? `Désigner ${row.name || row.email} comme Responsable Comptabilité & Finance ? Il ou elle signera le premier palier des besoins créés à partir de maintenant.`
      : `Retirer à ${row.name || row.email} le titre de Responsable Comptabilité & Finance ?`;
    if (!confirm(message)) return;
    try {
      await setUserRcf(row.djangoId, next);
      load();
    } catch {
      alert("Impossible de modifier le Responsable Comptabilité & Finance.");
    }
  }

  function renderContextMenu(row: MergedUser) {
    const isMe = row.email.toLowerCase() === myEmail;
    return (
      <>
        <ContextMenuLabel>{row.name || row.email}</ContextMenuLabel>
        {canEditRoles(row) && (
          <ContextMenuItem icon={Pencil} onClick={() => setEditing(row)}>
            Modifier les rôles
          </ContextMenuItem>
        )}
        {showGerant(row) && row.roles.length > 0 && (
          <ContextMenuItem icon={Crown} onClick={() => handleToggleGerant(row)}>
            {row.isGerant ? "Retirer le titre de gérant" : "Désigner comme gérant"}
          </ContextMenuItem>
        )}
        {showRcf(row) && row.roles.length > 0 && (
          <ContextMenuItem icon={Crown} onClick={() => handleToggleRcf(row)}>
            {row.isRcf ? "Retirer le titre de Resp. Compta & Finance" : "Désigner Resp. Compta & Finance"}
          </ContextMenuItem>
        )}
        {row.roles.length > 0 && !isMe && (
          <ContextMenuItem icon={Ban} onClick={() => handleDeactivate(row)}>
            Désactiver l&apos;accès
          </ContextMenuItem>
        )}
        {isSuperAdmin && !isMe && (
          <>
            <ContextMenuSeparator />
            <ContextMenuItem icon={Trash2} destructive onClick={() => askDeleteAccount(row)}>
              Supprimer l&apos;utilisateur
            </ContextMenuItem>
          </>
        )}
      </>
    );
  }

  if (error) return <p className="text-sm text-destructive">{error}</p>;
  if (!rows) {
    return (
      <div className="flex justify-center py-16">
        <Loader2 className="size-6 animate-spin text-neutral-400" />
      </div>
    );
  }

  return (
    <div>
      <div className="mb-6 flex items-start gap-3">
        <div className="flex-1">
          <h1 className="text-2xl font-semibold text-neutral-900">Utilisateurs &amp; Rôles</h1>
          <p className="mt-1.5 max-w-xl text-sm text-neutral-500">
            Le rôle et le département déterminent ce que chaque personne peut voir et faire. Toute modification est
            enregistrée dans l&apos;Audit Log. Clic droit sur une ligne pour les actions rapides.
          </p>
        </div>
        <span className="flex items-center gap-2 rounded-full border border-primary/30 bg-primary/10 px-3.5 py-1.5 text-xs font-semibold text-primary">
          <ShieldCheck className="size-3.5" /> Réservé au Super-Admin
        </span>
      </div>

      <div className="overflow-hidden rounded-xl border border-neutral-200 bg-white shadow-sm">
        <div className="flex items-center gap-3 border-b border-neutral-100 px-5 py-3.5">
          <div className="flex max-w-[320px] min-w-48 flex-1 items-center gap-2 rounded-lg border border-neutral-200 bg-neutral-50 px-3 py-2">
            <Search className="size-3.5 shrink-0 text-neutral-400" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Rechercher un utilisateur"
              className="w-full min-w-0 border-0 bg-transparent text-sm text-neutral-700 outline-none placeholder:text-neutral-400"
            />
          </div>
          <span className="flex-1" />
          {unprovisionedCount > 0 && (
            <span className="flex items-center gap-1.5 text-xs text-neutral-500">
              <span className="size-1.5 rounded-full bg-destructive" />
              {unprovisionedCount} compte{unprovisionedCount !== 1 ? "s" : ""} non provisionné{unprovisionedCount !== 1 ? "s" : ""}
            </span>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="table-responsive w-full text-sm">
            <thead className="bg-neutral-50 text-left text-[11px] font-semibold tracking-wide text-neutral-500 uppercase">
              <tr>
                <th className="px-5 py-3">Utilisateur</th>
                <th className="px-5 py-3">Rôle</th>
                <th className="px-5 py-3">Département</th>
                <th className="w-9 px-5 py-3" />
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {filtered.map((row, index) => (
                <ContextMenu
                  key={row.djangoId}
                  render={<tr />}
                  data-tour={index === 0 ? "module-rh-utilisateurs" : undefined}
                  className="data-[popup-open]:bg-primary/5"
                  menu={renderContextMenu(row)}
                >
                  <td className="px-5 py-3.5" data-label="Utilisateur">
                    <span className="flex items-center gap-3">
                      <span className="flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-full bg-neutral-100 text-[11px] font-semibold text-neutral-600">
                        {row.avatarUrl ? (
                          // eslint-disable-next-line @next/next/no-img-element -- Cloudinary URL, not a local/optimizable asset
                          <img src={row.avatarUrl} alt="" className="size-full object-cover" loading="lazy" decoding="async" />
                        ) : (
                          initials(row.name || row.email)
                        )}
                      </span>
                      <span>
                        <span className="flex items-center gap-1.5 font-medium text-neutral-900">
                          {row.name || "—"}
                          {isSuperAdmin && row.isGerant && (
                            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-700">Gérant</span>
                          )}
                          {isSuperAdmin && row.isRcf && (
                            <span className="rounded-full bg-sky-100 px-2 py-0.5 text-[10px] font-semibold text-sky-700">Resp. Compta & Finance</span>
                          )}
                        </span>
                        <span className="block text-xs text-neutral-400">{row.email}</span>
                      </span>
                    </span>
                  </td>
                  <td className="px-5 py-3.5" data-label="Rôle">
                    {row.roles.length > 0 ? (
                      <span className="flex flex-wrap justify-end gap-1 sm:justify-start">
                        {row.roles.map((r) => (
                          <span key={r} className="rounded-full bg-neutral-100 px-2.5 py-1 text-xs font-semibold text-neutral-700">
                            {ROLE_LABELS[r]}
                          </span>
                        ))}
                      </span>
                    ) : (
                      <span className="text-xs text-neutral-400">—</span>
                    )}
                  </td>
                  <td className="px-5 py-3.5 text-neutral-500" data-label="Département">
                    {row.departmentId ? departmentNameById.get(row.departmentId) ?? "—" : "—"}
                  </td>
                  <td className="px-5 py-3.5">
                    {row.roles.length > 0 || isSuperAdmin ? (
                      <Popover>
                        <PopoverTrigger
                          render={
                            <button
                              type="button"
                              className="flex size-7 items-center justify-center rounded-lg text-neutral-400 hover:bg-neutral-100 hover:text-neutral-700"
                            >
                              <MoreHorizontal className="size-4" />
                            </button>
                          }
                        />
                        <PopoverContent className="w-44 p-1" align="end">
                          {canEditRoles(row) && (
                            <button
                              type="button"
                              onClick={() => setEditing(row)}
                              className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs font-medium text-neutral-700 hover:bg-neutral-50"
                            >
                              Modifier les rôles
                            </button>
                          )}
                          {showGerant(row) && (
                            <button
                              type="button"
                              onClick={() => handleToggleGerant(row)}
                              className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-neutral-700 hover:bg-neutral-50"
                            >
                              {row.isGerant ? "Retirer le titre de gérant" : "Désigner comme gérant"}
                            </button>
                          )}
                          {showRcf(row) && (
                            <button
                              type="button"
                              onClick={() => handleToggleRcf(row)}
                              className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-neutral-700 hover:bg-neutral-50"
                            >
                              {row.isRcf ? "Retirer le titre de Resp. Compta & Finance" : "Désigner Resp. Compta & Finance"}
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => handleDeactivate(row)}
                            className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-destructive hover:bg-destructive/5"
                          >
                            Désactiver l&apos;accès
                          </button>
                          {isSuperAdmin && row.email.toLowerCase() !== myEmail && (
                            <button
                              type="button"
                              onClick={() => askDeleteAccount(row)}
                              className="block w-full rounded-lg px-2.5 py-1.5 text-left text-xs text-destructive hover:bg-destructive/5"
                            >
                              Supprimer l&apos;utilisateur
                            </button>
                          )}
                        </PopoverContent>
                      </Popover>
                    ) : (
                      <AddEmployeeSheet
                        onCreated={load}
                        initialIdentity={{ firstName: row.firstName, lastName: row.lastName, email: row.email }}
                        trigger={
                          <button
                            type="button"
                            className="rounded-full bg-neutral-900 px-3 py-1 text-xs font-semibold text-white hover:bg-neutral-700"
                          >
                            Provisionner
                          </button>
                        }
                      />
                    )}
                  </td>
                </ContextMenu>
              ))}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-4 py-8 text-center text-neutral-400">
                    {rows.length === 0 ? "Aucun utilisateur pour l'instant." : "Aucun résultat."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {editing && (
        <UserEditModal
          key={editing.djangoId}
          user={editing}
          onSaved={load}
          open
          onOpenChange={(open) => !open && setEditing(null)}
        />
      )}

      <ConfirmModal
        open={toDelete !== null}
        onOpenChange={(open) => !open && setToDelete(null)}
        title="Supprimer l'utilisateur"
        description={
          toDelete
            ? `Dernière confirmation. ${toDelete.name || toDelete.email} sera retiré(e) de l'application : connexion supprimée, rôles, titres et projets retirés. Sa fiche employé et l'historique (journal, temps saisis) sont conservés.`
            : ""
        }
        confirmLabel="Supprimer"
        requireTyping="SUPPRIMER"
        onConfirm={async () => {
          if (toDelete) await handleDeleteAccount(toDelete);
        }}
      />
    </div>
  );
}
