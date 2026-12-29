"use client";

import { useEffect, useRef, useState } from "react";
import { Camera, Check, KeyRound, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { inputClass, labelClass, readOnlyInputClass } from "@/components/admin/form-styles";
import { useAuth } from "@/lib/auth/auth-context";
import { useProfileModal } from "@/lib/admin/profile-modal-context";
import { updateOwnProfile } from "@/lib/firebase/profile";
import { getMe, updateMe } from "@/lib/api/me";
import { ApiError } from "@/lib/api/client";
import { changePassword, friendlyAuthError } from "@/lib/firebase/auth";
import { uploadAvatar } from "@/lib/api/upload";
import { ROLE_LABELS, profileRoles } from "@/lib/firebase/types";

function initials(firstName?: string, lastName?: string) {
  return `${firstName?.[0] ?? ""}${lastName?.[0] ?? ""}`.toUpperCase() || "?";
}

export function ProfileSheet() {
  const { user, profile, refreshProfile } = useAuth();
  const { open, closeProfileModal } = useProfileModal();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [phone, setPhone] = useState("");
  const [avatarUrl, setAvatarUrl] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open && profile) {
      setFirstName(profile.firstName ?? "");
      setLastName(profile.lastName ?? "");
      setAvatarUrl(profile.avatarUrl ?? null);
      setSaved(false);
      setError(null);
    }
  }, [open, profile]);

  // Téléphone : stocké (chiffré) côté Django, pas dans le profil Firestore.
  useEffect(() => {
    if (!open) return;
    getMe().then((me) => setPhone(me.phone ?? "")).catch(() => {});
  }, [open]);

  if (!user || !profile) return null;

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !user) return;
    setError(null);
    setUploading(true);
    try {
      const newAvatarUrl = await uploadAvatar(file);
      setAvatarUrl(newAvatarUrl);
      await updateMe({ avatar_url: newAvatarUrl });
      await updateOwnProfile(user.uid, { firstName, lastName, avatarUrl: newAvatarUrl });
      await refreshProfile();
      setSaved(true);
    } catch {
      setError("Impossible de charger cette photo. Réessayez.");
    } finally {
      setUploading(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!user) return;
    setError(null);
    setSaved(false);
    setSaving(true);
    try {
      await updateOwnProfile(user.uid, { firstName, lastName, avatarUrl });
      const me = await updateMe({ first_name: firstName, last_name: lastName, avatar_url: avatarUrl, phone: phone.trim() });
      setPhone(me.phone ?? "");
      await refreshProfile();
      setSaved(true);
    } catch (err) {
      const phoneError = err instanceof ApiError ? (err.body as { phone?: string[] } | undefined)?.phone?.[0] : undefined;
      setError(phoneError ?? "Impossible d'enregistrer les modifications. Réessayez.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Sheet open={open} onOpenChange={(next) => { if (!next) closeProfileModal(); }}>
      <SheetContent title="Mon profil">
        <form onSubmit={handleSubmit} className="space-y-5">
          {error && (
            <p className="rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">
              {error}
            </p>
          )}

          <div className="flex flex-col items-center gap-3 pb-2">
            <div className="relative">
              <span className="flex size-20 items-center justify-center overflow-hidden rounded-full bg-primary/10 text-xl font-semibold text-primary">
                {avatarUrl ? (
                  // eslint-disable-next-line @next/next/no-img-element -- Supabase Storage URL, not a local/optimizable asset
                  <img src={avatarUrl} alt="" className="size-full object-cover" loading="lazy" decoding="async" />
                ) : (
                  initials(firstName, lastName)
                )}
              </span>
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
                aria-label="Changer la photo de profil"
                className="absolute -bottom-1 -right-1 flex size-7 items-center justify-center rounded-full bg-neutral-900 text-white shadow-sm transition-colors hover:bg-neutral-700 disabled:opacity-50"
              >
                {uploading ? <Loader2 className="size-3.5 animate-spin" /> : <Camera className="size-3.5" />}
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept=".png,.jpg,.jpeg,.webp,.gif"
                onChange={handleFileChange}
                className="hidden"
              />
            </div>
            <p className="text-xs text-neutral-400">JPG, PNG — 5 Mo max</p>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <label className="block">
              <span className={labelClass}>Prénom</span>
              <input value={firstName} onChange={(e) => setFirstName(e.target.value)} className={inputClass} required />
            </label>
            <label className="block">
              <span className={labelClass}>Nom</span>
              <input value={lastName} onChange={(e) => setLastName(e.target.value)} className={inputClass} required />
            </label>
          </div>

          <label className="block">
            <span className={labelClass}>Email</span>
            <input value={profile.email} disabled className={readOnlyInputClass} />
          </label>

          <label className="block">
            <span className={labelClass}>Téléphone</span>
            <input
              type="tel"
              inputMode="tel"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="+241 77 12 34 56"
              autoComplete="tel"
              className={inputClass}
            />
          </label>

          <label className="block">
            <span className={labelClass}>Rôle{profileRoles(profile).length > 1 ? "s" : ""}</span>
            <input
              value={profileRoles(profile).map((r) => ROLE_LABELS[r]).join(" · ") || "—"}
              disabled
              className={readOnlyInputClass}
            />
          </label>

          <div className="flex items-center gap-3 pt-2">
            <Button type="submit" disabled={saving || uploading} className="rounded-full px-6">
              {saving ? <Loader2 className="size-4 animate-spin" /> : "Enregistrer"}
            </Button>
            {saved && (
              <span className="flex items-center gap-1.5 text-xs text-primary">
                <Check className="size-3.5" /> Enregistré
              </span>
            )}
          </div>
        </form>

        <PasswordForm />
      </SheetContent>
    </Sheet>
  );
}

/** Changement du mot de passe de connexion (Firebase) : mot de passe
 * actuel exigé, nouveau saisi deux fois. */
function PasswordForm() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setMessage(null);
    if (next.length < 8) return setMessage({ ok: false, text: "Le nouveau mot de passe doit faire au moins 8 caractères." });
    if (next !== confirm) return setMessage({ ok: false, text: "Les deux nouveaux mots de passe ne correspondent pas." });
    if (next === current) return setMessage({ ok: false, text: "Le nouveau mot de passe doit être différent de l'actuel." });
    setBusy(true);
    try {
      await changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirm("");
      setMessage({ ok: true, text: "Mot de passe modifié." });
    } catch (err) {
      setMessage({ ok: false, text: friendlyAuthError(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="mt-8 space-y-4 border-t border-neutral-200 pt-6">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-neutral-900">
        <KeyRound className="size-4" /> Changer le mot de passe
      </h3>
      <label className="block">
        <span className={labelClass}>Mot de passe actuel</span>
        <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" className={inputClass} required />
      </label>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="block">
          <span className={labelClass}>Nouveau mot de passe</span>
          <input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" minLength={8} className={inputClass} required />
        </label>
        <label className="block">
          <span className={labelClass}>Confirmer</span>
          <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" minLength={8} className={inputClass} required />
        </label>
      </div>
      {message && (
        <p className={message.ok ? "flex items-center gap-1.5 text-xs text-primary" : "rounded-lg border border-destructive/30 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive"}>
          {message.ok && <Check className="size-3.5" />} {message.text}
        </p>
      )}
      <Button type="submit" variant="outline" disabled={busy} className="rounded-full px-6">
        {busy ? <Loader2 className="size-4 animate-spin" /> : "Modifier le mot de passe"}
      </Button>
    </form>
  );
}
