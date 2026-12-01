"""Stockage des fichiers sur Cloudflare R2 (API compatible S3).

Pourquoi : la bande passante sortante de R2 est gratuite et l'offre gratuite
couvre 10 Go ; Supabase Storage décompte chaque téléchargement de son quota
(5 Go/mois en gratuit). Supabase ne garde plus que la base de données.

Activation en deux temps, pour une bascule sans perte :
  1. Variables R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY,
     R2_PUBLIC_BUCKET, R2_PRIVATE_BUCKET, R2_PUBLIC_BASE_URL renseignées :
     la commande `migrate_storage_to_r2` peut copier les fichiers existants.
  2. STORAGE_BACKEND=r2 : les envois vont dans R2 et les liens sont signés
     par R2. Tant que cette variable est absente, rien ne change (Supabase).

Rangement : le bucket privé reproduit les buckets Supabase en préfixe
(`pieces_jointes/…`, `documents/…`, `demandes-projet/…`), le bucket public
reçoit `site-content/…`. Un même chemin en base désigne donc le même fichier
avant et après la bascule.

Signer un lien R2 est un calcul local (signature SigV4), sans appel réseau :
contrairement à Supabase, rien à mettre en cache.
"""
import os
import threading

_client = None
_client_lock = threading.Lock()

REQUIRED_VARS = (
    'R2_ACCOUNT_ID', 'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY',
    'R2_PUBLIC_BUCKET', 'R2_PRIVATE_BUCKET', 'R2_PUBLIC_BASE_URL',
)
# Les chemins sont des UUID : un fichier ne change jamais sous le même nom,
# le CDN et les navigateurs peuvent le garder un an.
IMMUTABLE_CACHE = 'public, max-age=31536000, immutable'


def r2_configured() -> bool:
    return all(os.environ.get(name) for name in REQUIRED_VARS)


def r2_enabled() -> bool:
    """Envois et liens servis par R2 (après la copie des fichiers)."""
    return os.environ.get('STORAGE_BACKEND', '').lower() == 'r2' and r2_configured()


def public_bucket() -> str:
    return os.environ['R2_PUBLIC_BUCKET']


def private_bucket() -> str:
    return os.environ['R2_PRIVATE_BUCKET']


def client():
    """Client S3 vers R2, créé une fois par processus (import paresseux :
    boto3 n'est chargé que si R2 sert vraiment)."""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                import boto3
                from botocore.config import Config
                _client = boto3.client(
                    's3',
                    endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
                    aws_access_key_id=os.environ['R2_ACCESS_KEY_ID'],
                    aws_secret_access_key=os.environ['R2_SECRET_ACCESS_KEY'],
                    region_name='auto',
                    config=Config(signature_version='s3v4', retries={'max_attempts': 3, 'mode': 'standard'}),
                )
    return _client


def private_key(logical_bucket: str, path: str) -> str:
    return f'{logical_bucket}/{path}'


def put(bucket: str, key: str, data: bytes, content_type: str, cache_control: str | None = None,
        overwrite: bool = False) -> None:
    extra = {'ContentType': content_type}
    if cache_control:
        extra['CacheControl'] = cache_control
    if not overwrite:
        # Refus d'écraser un objet existant (R2 gère les écritures
        # conditionnelles) : même garantie que x-upsert: false côté Supabase.
        extra['IfNoneMatch'] = '*'
    client().put_object(Bucket=bucket, Key=key, Body=data, **extra)


def get(bucket: str, key: str) -> bytes:
    return client().get_object(Bucket=bucket, Key=key)['Body'].read()


def size(bucket: str, key: str) -> int:
    return int(client().head_object(Bucket=bucket, Key=key)['ContentLength'])


def exists(bucket: str, key: str) -> bool:
    from botocore.exceptions import ClientError
    try:
        client().head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if exc.response.get('Error', {}).get('Code') in ('404', 'NoSuchKey', 'NotFound'):
            return False
        raise


def delete(bucket: str, key: str) -> None:
    client().delete_object(Bucket=bucket, Key=key)


def presign(bucket: str, key: str, ttl_seconds: int, download: bool = True) -> str:
    """Lien temporaire (7 jours au plus, limite de la signature S3).
    `download` : servi en pièce jointe, jamais exécuté dans la page —
    même défense que `download: true` côté Supabase."""
    params = {'Bucket': bucket, 'Key': key}
    if download:
        params['ResponseContentDisposition'] = 'attachment'
    return client().generate_presigned_url(
        'get_object', Params=params, ExpiresIn=min(int(ttl_seconds), 7 * 24 * 3600),
    )


def public_url(key: str) -> str:
    return f"{os.environ['R2_PUBLIC_BASE_URL'].rstrip('/')}/{key}"
