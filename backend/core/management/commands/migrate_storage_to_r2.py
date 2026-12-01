"""Copie des fichiers de Supabase Storage vers Cloudflare R2.

    python manage.py migrate_storage_to_r2 --dry-run      # inventaire seul
    python manage.py migrate_storage_to_r2                # copie
    python manage.py migrate_storage_to_r2 --rewrite-urls # + adresses publiques en base

- Rien n'est supprimé de Supabase : les anciens liens restent valables tant
  qu'on ne vide pas les buckets à la main, une fois la bascule vérifiée.
- Relançable sans risque : un fichier déjà présent dans R2 est sauté. On la
  relance juste après STORAGE_BACKEND=r2 pour rattraper les fichiers envoyés
  entre la première copie et la bascule.
- --rewrite-urls remplace, dans toutes les colonnes texte et JSON de la base,
  l'adresse publique Supabase des visuels du site par celle de R2. Les
  fichiers privés n'ont rien à réécrire : la base garde leur chemin, et les
  liens sont signés à la lecture.
"""
import json
import os

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import models

from core import r2
from core.storage import (
    ATTACHMENTS_BUCKET_NAME, BUCKET_NAME, PRIVATE_BUCKET_NAME, PROJECT_REQUEST_BUCKET_NAME,
    _session, _supabase_config,
)

PRIVATE_SOURCES = (ATTACHMENTS_BUCKET_NAME, PRIVATE_BUCKET_NAME, PROJECT_REQUEST_BUCKET_NAME)


class Command(BaseCommand):
    help = 'Copie les fichiers de Supabase Storage vers Cloudflare R2.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Inventaire sans copie.')
        parser.add_argument('--rewrite-urls', action='store_true',
                            help='Réécrit en base les adresses publiques Supabase vers R2.')
        parser.add_argument('--bucket', action='append', help='Limiter à un bucket Supabase (répétable).')

    def handle(self, *args, **options):
        if not r2.r2_configured():
            raise CommandError('Variables R2 manquantes : ' + ', '.join(v for v in r2.REQUIRED_VARS if not os.environ.get(v)))
        self.url, self.key = _supabase_config()
        dry = options['dry_run']
        buckets = options['bucket'] or [BUCKET_NAME, *PRIVATE_SOURCES]

        totals = {'copiés': 0, 'déjà présents': 0, 'erreurs': 0, 'octets': 0}
        for bucket in buckets:
            target = r2.public_bucket() if bucket == BUCKET_NAME else r2.private_bucket()
            self.stdout.write(f'— {bucket} → {target}')
            for path, mimetype, size in self._walk(bucket):
                key = f'{bucket}/{path}'
                try:
                    if r2.exists(target, key):
                        totals['déjà présents'] += 1
                        continue
                    if dry:
                        totals['copiés'] += 1
                        totals['octets'] += size
                        continue
                    data = self._download(bucket, path)
                    r2.put(
                        target, key, data, mimetype or 'application/octet-stream',
                        cache_control=r2.IMMUTABLE_CACHE if bucket == BUCKET_NAME else None,
                    )
                    totals['copiés'] += 1
                    totals['octets'] += len(data)
                except Exception as exc:  # un fichier en échec n'arrête pas les autres
                    totals['erreurs'] += 1
                    self.stderr.write(f'  ÉCHEC {key} : {exc}')

        verb = 'à copier' if dry else 'copiés'
        self.stdout.write(self.style.SUCCESS(
            f"{totals['copiés']} fichiers {verb} ({totals['octets'] / 1_048_576:.1f} Mo), "
            f"{totals['déjà présents']} déjà dans R2, {totals['erreurs']} en erreur."
        ))

        if options['rewrite_urls']:
            self._rewrite_public_urls(dry)

    # -- Supabase ---------------------------------------------------------
    def _headers(self):
        return {'Authorization': f'Bearer {self.key}', 'apikey': self.key}

    def _walk(self, bucket, prefix=''):
        """Tous les objets du bucket (les dossiers sont parcourus)."""
        offset = 0
        while True:
            response = _session.post(
                f'{self.url}/storage/v1/object/list/{bucket}', headers=self._headers(), timeout=30,
                json={'prefix': prefix, 'limit': 1000, 'offset': offset, 'sortBy': {'column': 'name', 'order': 'asc'}},
            )
            if response.status_code != 200:
                self.stderr.write(f'  Liste impossible pour {bucket}/{prefix} : {response.text}')
                return
            entries = response.json()
            for entry in entries:
                name = entry['name']
                path = f'{prefix}/{name}' if prefix else name
                if entry.get('id') is None:  # dossier
                    yield from self._walk(bucket, path)
                elif name != '.emptyFolderPlaceholder':
                    meta = entry.get('metadata') or {}
                    yield path, meta.get('mimetype'), int(meta.get('size') or 0)
            if len(entries) < 1000:
                return
            offset += 1000

    def _download(self, bucket, path) -> bytes:
        response = _session.get(f'{self.url}/storage/v1/object/{bucket}/{path}', headers=self._headers(), timeout=120)
        if response.status_code != 200:
            raise RuntimeError(f'téléchargement {response.status_code}')
        return response.content

    # -- Adresses publiques en base ----------------------------------------
    def _rewrite_public_urls(self, dry):
        old = f'{self.url}/storage/v1/object/public/{BUCKET_NAME}/'
        new = f"{os.environ['R2_PUBLIC_BASE_URL'].rstrip('/')}/{BUCKET_NAME}/"
        changed_rows = 0
        for model in apps.get_models():
            if model._meta.proxy or not model._meta.managed:
                continue
            for field in model._meta.concrete_fields:
                # Champs chiffrés (django-cryptography) : illisibles en SQL, et
                # n'hébergent pas d'adresses de visuels.
                if 'Encrypt' in type(field).__name__:
                    continue
                if isinstance(field, models.JSONField):
                    changed_rows += self._rewrite_json(model, field, old, new, dry)
                elif isinstance(field, (models.CharField, models.TextField)):
                    rows = model._default_manager.filter(**{f'{field.name}__contains': old})
                    for obj in rows.only('pk', field.attname):
                        value = getattr(obj, field.attname)
                        changed_rows += 1
                        if not dry:
                            model._default_manager.filter(pk=obj.pk).update(**{field.attname: value.replace(old, new)})
        verb = 'à réécrire' if dry else 'réécrites'
        self.stdout.write(self.style.SUCCESS(f'{changed_rows} valeurs {verb} ({old} → {new}).'))

    def _rewrite_json(self, model, field, old, new, dry) -> int:
        count = 0
        for obj in model._default_manager.exclude(**{f'{field.attname}__isnull': True}).only('pk', field.attname).iterator():
            raw = json.dumps(getattr(obj, field.attname), ensure_ascii=False)
            if old not in raw:
                continue
            count += 1
            if not dry:
                model._default_manager.filter(pk=obj.pk).update(**{field.attname: json.loads(raw.replace(old, new))})
        return count
