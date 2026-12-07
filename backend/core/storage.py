import io
import logging
import os
import re
import uuid

import cloudinary
import cloudinary.uploader
import requests
from django.core.exceptions import ValidationError
from django.core.files.base import File
from django.core.files.storage import Storage
from django.utils import timezone
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

BUCKET_NAME = 'site-content'
MAX_UPLOAD_SIZE = 5 * 1024 * 1024  # 5 Mo — pre-compression, checked on the raw upload
# Uploaded screenshots/photos routinely arrive at several megabytes and
# full camera resolution — nothing on this site is ever displayed larger
# than this, and serving the original made every page agonizingly slow.
MAX_IMAGE_DIMENSION = 1920

MAX_VIDEO_UPLOAD_SIZE = 25 * 1024 * 1024  # 25 Mo — short demo clips only, not full-length video
MAX_FILE_UPLOAD_SIZE = 20 * 1024 * 1024  # 20 Mo — matches the chat-attachment cap from the (now unused) storage.rules

# ---------------------------------------------------------------------------
# Types de fichiers : l'extension décide, jamais le client
# ---------------------------------------------------------------------------
# `UploadedFile.content_type` est l'en-tête multipart envoyé par le
# navigateur. Django ne le valide pas et ne le dérive pas du contenu : c'est
# une valeur que l'émetteur choisit. Les fonctions ci-dessous validaient
# pourtant contre lui, puis le renvoyaient tel quel à Supabase comme
# Content-Type de stockage — donc l'émetteur décidait aussi de la façon dont
# son fichier serait servi plus tard, depuis un bucket public.
#
# On inverse : l'extension du nom détermine le type, via ces tables, et
# l'en-tête client n'est jamais consulté. Un type absent de la table ne peut
# être ni accepté ni servi.
#
# image/svg+xml n'y figure plus. Un SVG est un document scriptable, pas une
# image : servi inline depuis le bucket public, il exécute son script sur
# l'origine Supabase du projet. Il n'existe pas de façon sûre de servir du
# SVG déposé par un utilisateur depuis une origine qui compte, sauf à le
# désinfecter — ce que ce module ne fait pas. Les logos vectoriels du site
# vitrine restent servis depuis les fichiers statiques du dépôt frontend.
IMAGE_MIME_BY_EXTENSION = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    # GIF traverse sans recompression (Pillow n'en garderait qu'une image),
    # mais ce n'est pas un format scriptable.
    '.gif': 'image/gif',
}

VIDEO_MIME_BY_EXTENSION = {
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.mov': 'video/quicktime',
}

# Formats que Pillow abîmerait à la recompression : ils traversent tels quels.
# Exprimé en extensions et non en types déclarés, pour la même raison.
PASSTHROUGH_EXTENSIONS = {'.gif'}

# ---------------------------------------------------------------------------
# Bucket privé "pieces_jointes" — avatars et pièces jointes chat
# ---------------------------------------------------------------------------
# Décision du 10/09/2026 (docs/ROADMAP_TECHNIQUE.md) : tout document envoyé
# depuis l'espace admin (photo de profil, pièce jointe de messagerie) va dans
# ce bucket privé plutôt que le bucket public `site-content` ou Cloudinary.
# Servi uniquement par URL signée — jamais de chemin public direct.
ATTACHMENTS_BUCKET_NAME = 'pieces_jointes'
MAX_ATTACHMENT_SIZE = 15 * 1024 * 1024  # 15 Mo — plafond du bucket, avatar et pièce jointe confondus

# Sous-ensemble image de la liste ci-dessous : un avatar n'a pas de raison
# d'être un PDF ou un fichier audio. Ni WebP ni GIF (contrairement à
# IMAGE_MIME_BY_EXTENSION, pensée pour le CMS) : hors de la liste communiquée
# pour ce bucket.
AVATAR_MIME_BY_EXTENSION = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
}

# Pièces jointes chat — liste exacte demandée pour ce bucket. Pas
# d'exécutables ni de scripts (vecteur XSS/malware si le lien est cliqué par
# un collègue qui fait confiance au domaine). Le SVG n'y figure pas : c'est
# un document scriptable, pas une image, et un bucket privé ne change rien à
# ce risque — quiconque ouvre l'URL signée exécute le script qu'elle
# contiendrait, exactement comme si le bucket était public.
ADMIN_ATTACHMENT_MIME_BY_EXTENSION = {
    **AVATAR_MIME_BY_EXTENSION,
    '.pdf': 'application/pdf',
    '.doc': 'application/msword',
    '.md': 'text/markdown',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
}

# URLs signées à durée longue : stockées telles quelles (User.avatar_url,
# pièce jointe dans un message Firestore) et jamais re-signées à la lecture —
# décision du 10/09/2026, voir docs/ROADMAP_TECHNIQUE.md. Sept jours plutôt
# que les 5 minutes des justificatifs comptables : ceux-là s'ouvrent depuis
# l'écran qui vient de les afficher, ceux-ci doivent rester utilisables
# longtemps après l'upload sans mécanisme de renouvellement.
#
# Conséquence assumée : passé ce délai, un lien qui n'a pas été régénéré
# (personne n'a re-uploadé, aucun job de renouvellement n'existe) cesse de
# fonctionner en silence.
LONG_SIGNED_URL_TTL_SECONDS = 7 * 24 * 3600

# ---------------------------------------------------------------------------
# Bucket privé "demandes-projet" — pièces jointes du formulaire public
# ---------------------------------------------------------------------------
# Un PDF déposé avec une demande de projet (portail public, avant tout
# compte) : rangé par référence de suivi puis par date, pour qu'un dossier
# se retrouve d'un coup d'œil dans Supabase sans avoir à interroger la base.
PROJECT_REQUEST_BUCKET_NAME = 'demandes-projet'
MAX_PROJECT_REQUEST_FILE_SIZE = 15 * 1024 * 1024  # 15 Mo
PROJECT_REQUEST_MIME_BY_EXTENSION = {'.pdf': 'application/pdf'}


def _resolve_upload_type(file, mime_by_extension: dict[str, str]) -> tuple[str, str]:
    """Renvoie (extension, type MIME) déduits du nom, ou lève ValidationError.

    Le message d'erreur cite l'extension et non le type déclaré : c'est
    l'extension qui décide désormais, autant que le refus le dise.
    """
    extension = os.path.splitext(file.name or '')[1].lower()
    content_type = mime_by_extension.get(extension)
    if content_type is None:
        autorisees = ', '.join(sorted(mime_by_extension))
        raise ValidationError(
            f'Type de fichier non autorisé : « {extension or file.name} ». '
            f'Extensions acceptées : {autorisees}.'
        )
    return extension, content_type

_bucket_ensured = False

# Les appels Supabase passaient par les fonctions de module `requests.*`, qui
# ouvrent une connexion neuve a chaque fois : DNS, TCP et TLS repayes par
# requete. Une Session reutilise la connexion keep-alive, ce qui compte
# d'autant plus que signer une URL est un aller-retour par piece affichee.
_session = requests.Session()


def _supabase_config() -> tuple[str, str]:
    url = os.environ.get('SUPABASE_URL')
    key = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
    if not url or not key:
        raise RuntimeError('SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY ne sont pas configurées.')
    return url.rstrip('/'), key


# Types acceptés par le bucket lui-même, en plus de la validation déjà faite
# côté serveur (_resolve_upload_type) — les deux tables qui transitent par
# _upload_bytes vers ce bucket : IMAGE_MIME_BY_EXTENSION et
# VIDEO_MIME_BY_EXTENSION. Sans ce paramètre à la création, Supabase pose une
# liste vide par défaut (aucun type autorisé) plutôt que "tout autoriser" —
# c'est ce qui provoquait le 415 invalid_mime_type sur chaque upload d'image,
# quel que soit le type, dès que le bucket existait déjà sans cette liste.
BUCKET_ALLOWED_MIME_TYPES = sorted({*IMAGE_MIME_BY_EXTENSION.values(), *VIDEO_MIME_BY_EXTENSION.values()})


def _ensure_bucket() -> None:
    """Idempotent, once per process — creates the public bucket if it
    doesn't exist yet, and (re)asserts its allowed MIME types either way,
    even on an already-existing bucket : une restriction posée à la main
    dans le tableau de bord Supabase (ou jamais définie à la création)
    survivait sinon indéfiniment, aucun appel ne la corrigeant plus une fois
    le bucket créé. Public: these are marketing-site assets (partner logos,
    team photos) meant to be served directly to site visitors, same trust
    level as a static image in the frontend repo."""
    global _bucket_ensured
    if _bucket_ensured:
        return
    url, key = _supabase_config()
    headers = {'Authorization': f'Bearer {key}', 'apikey': key}
    payload = {
        'id': BUCKET_NAME, 'name': BUCKET_NAME, 'public': True,
        'allowed_mime_types': BUCKET_ALLOWED_MIME_TYPES,
    }
    response = _session.post(
        f'{url}/storage/v1/bucket', json=payload, headers=headers, timeout=10,
    )
    if response.status_code not in (200, 201):
        if 'already exists' not in response.text:
            logger.warning('Could not create Supabase bucket %s: %s', BUCKET_NAME, response.text)
        # Bucket déjà là — POST ne le met pas à jour, il faut un PUT explicite
        # pour corriger une liste de types restée vide ou trop étroite.
        update = _session.put(
            f'{url}/storage/v1/bucket/{BUCKET_NAME}',
            json={'public': True, 'allowed_mime_types': BUCKET_ALLOWED_MIME_TYPES},
            headers=headers, timeout=10,
        )
        if update.status_code not in (200, 201):
            logger.warning('Could not update Supabase bucket %s: %s', BUCKET_NAME, update.text)
    _bucket_ensured = True


def _resize_and_compress(file) -> tuple[bytes, str, str]:
    """Downscales to MAX_IMAGE_DIMENSION and recompresses. Images with
    transparency stay PNG (optimized); everything else becomes JPEG, by
    far the biggest win on typical photo/screenshot uploads."""
    try:
        image = Image.open(file)
        image = ImageOps.exif_transpose(image)  # respect the camera's rotation
    except Exception as exc:
        raise ValidationError(f'Image invalide ou corrompue : {exc}')

    has_alpha = image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info)

    if image.width > MAX_IMAGE_DIMENSION or image.height > MAX_IMAGE_DIMENSION:
        image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.LANCZOS)

    buffer = io.BytesIO()
    if has_alpha:
        image.save(buffer, format='PNG', optimize=True)
        content_type, extension = 'image/png', '.png'
    else:
        image.convert('RGB').save(buffer, format='JPEG', quality=82, optimize=True)
        content_type, extension = 'image/jpeg', '.jpg'
    return buffer.getvalue(), content_type, extension


def _cloudinary_configure() -> None:
    cloud_name = os.environ.get('CLOUDINARY_CLOUD_NAME')
    api_key = os.environ.get('CLOUDINARY_API_KEY')
    api_secret = os.environ.get('CLOUDINARY_API_SECRET')
    if not all([cloud_name, api_key, api_secret]):
        raise RuntimeError('CLOUDINARY_CLOUD_NAME/CLOUDINARY_API_KEY/CLOUDINARY_API_SECRET ne sont pas configurées.')
    cloudinary.config(cloud_name=cloud_name, api_key=api_key, api_secret=api_secret, secure=True)


def _upload_to_cloudinary(data: bytes, folder: str, extension: str = '') -> str:
    """Uploads to Cloudinary, returns its public (secure) URL.

    Non appelée aujourd'hui — `upload_avatar` et `upload_file` (pièces
    jointes chat) sont temporairement repassées sur `_upload_bytes`
    (Supabase), voir leur docstring. Gardée telle quelle : c'est
    exactement ce dont la bascule V2 vers Cloudinary aura besoin pour ces
    deux chemins, pas la peine de la réécrire à ce moment-là.

    resource_type='auto' laisse Cloudinary distinguer image/vidéo/fichier
    sans que l'appelant ait à le savoir à l'avance.

    `extension` est celle validée par _resolve_upload_type, jamais celle du
    nom d'origine. Cloudinary sert un fichier « raw » avec le type déduit de
    l'extension du public_id : la laisser vide, comme avant, revenait à lui
    faire deviner le type depuis les octets d'un fichier que l'utilisateur
    a choisi.
    """
    _cloudinary_configure()
    try:
        result = cloudinary.uploader.upload(
            io.BytesIO(data),
            folder=folder,
            public_id=f'{uuid.uuid4()}{extension}',
            resource_type='auto',
        )
    except Exception as exc:
        raise RuntimeError(f"Échec de l'upload vers Cloudinary : {exc}")
    return result['secure_url']


def upload_avatar(file) -> str:
    """Uploads a profile photo to the private 'pieces_jointes' bucket,
    returns a signed URL valid LONG_SIGNED_URL_TTL_SECONDS.

    Décision du 10/09/2026 (docs/ROADMAP_TECHNIQUE.md) : avatars et pièces
    jointes chat vont dans ce bucket privé plutôt que Cloudinary (prévu pour
    la V2) ou le bucket public `site-content`. Toujours recompressé — .png
    ou .jpeg uniquement pour un avatar, jamais de passthrough GIF ici,
    contrairement à upload_image côté CMS.
    """
    _resolve_upload_type(file, AVATAR_MIME_BY_EXTENSION)  # valide, lève sinon
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')

    data, content_type, extension = _resize_and_compress(file)
    path = _upload_to_private_bucket(ATTACHMENTS_BUCKET_NAME, data, content_type, extension, 'avatars')
    return _sign_private_url(ATTACHMENTS_BUCKET_NAME, path, LONG_SIGNED_URL_TTL_SECONDS)


def upload_image(file, folder: str) -> str:
    """Uploads an image to Supabase Storage, returns its public URL.
    `file` is a Django UploadedFile (request.FILES['file']). Raises
    django.core.exceptions.ValidationError for oversized/wrong-type/corrupt
    files (the view turns that into a 400) — never silently accepts a bad
    file. Resized/recompressed before upload — see _resize_and_compress."""
    extension, content_type = _resolve_upload_type(file, IMAGE_MIME_BY_EXTENSION)
    if file.size > MAX_UPLOAD_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (5 Mo).')

    if extension in PASSTHROUGH_EXTENSIONS:
        return _upload_bytes(file.read(), content_type, extension, folder)

    # Après recompression, le type et l'extension viennent de Pillow, donc
    # du serveur : ils remplacent ceux déduits du nom.
    data, recompressed_type, recompressed_extension = _resize_and_compress(file)
    return _upload_bytes(data, recompressed_type, recompressed_extension, folder)


def upload_video(file, folder: str) -> str:
    """Same as upload_image, but for the short demo clips used as a
    project's video_src — bigger size cap, video extensions only."""
    extension, content_type = _resolve_upload_type(file, VIDEO_MIME_BY_EXTENSION)
    if file.size > MAX_VIDEO_UPLOAD_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (25 Mo).')
    return _upload_bytes(file.read(), content_type, extension, folder)


def upload_file(file, folder: str) -> str:
    """Uploads a chat attachment to the private 'pieces_jointes' bucket,
    returns a signed URL valid LONG_SIGNED_URL_TTL_SECONDS. Type-restricted
    to ADMIN_ATTACHMENT_MIME_BY_EXTENSION — un fichier authentifié uploadé
    n'est pas pour autant un fichier de confiance ; un exécutable/script
    partagé en pièce jointe piège les collègues qui font confiance au lien.

    Décision du 10/09/2026 (docs/ROADMAP_TECHNIQUE.md) : bucket privé plutôt
    que Cloudinary (prévu V2) ou le bucket public `site-content`. Une pièce
    jointe chat n'est donc plus accessible par une URL devinée ou listée —
    seule l'URL signée, communiquée par le message lui-même, l'ouvre.
    """
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    path = _upload_to_private_bucket(ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, folder)
    return _sign_private_url(ATTACHMENTS_BUCKET_NAME, path, LONG_SIGNED_URL_TTL_SECONDS)


def _upload_bytes(data: bytes, content_type: str, extension: str, folder: str) -> str:
    path = f'{folder}/{uuid.uuid4()}{extension}'
    from core import r2
    if r2.r2_enabled():
        # Bucket public R2, servi par le CDN Cloudflare (bande passante gratuite).
        key = f'{BUCKET_NAME}/{path}'
        r2.put(r2.public_bucket(), key, data, content_type, cache_control=r2.IMMUTABLE_CACHE)
        return r2.public_url(key)

    _ensure_bucket()
    url, key = _supabase_config()

    response = _session.post(
        f'{url}/storage/v1/object/{BUCKET_NAME}/{path}',
        headers={
            'Authorization': f'Bearer {key}',
            'apikey': key,
            'Content-Type': content_type,
        },
        data=data,
        timeout=30,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError(f"Échec de l'upload vers Supabase Storage : {response.text}")

    return f'{url}/storage/v1/object/public/{BUCKET_NAME}/{path}'


# ---------------------------------------------------------------------------
# Buckets privés génériques — `pieces_jointes` et `demandes-projet`
# ---------------------------------------------------------------------------
# Suivi séparé de `_private_bucket_ensured` (bucket `documents`, justificatifs
# comptables) : cette dernière est déjà couverte par ses propres tests
# (`PrivateBucketGuardTests`, qui posent/lisent ce booléen directement) et
# n'a aucune raison d'être touchée pour ajouter deux buckets de plus.
_private_buckets_ensured: set[str] = set()


def _ensure_bucket_private_generic(bucket_name: str) -> None:
    """Même vérification que `_ensure_private_bucket`, pour un bucket
    quelconque : créé s'il n'existe pas, et si un bucket du même nom existe
    déjà, on vérifie qu'il est bien privé plutôt que de le supposer — un
    bucket créé public à la main exposerait tout ce qu'on y dépose sans que
    rien ne le signale.
    """
    if bucket_name in _private_buckets_ensured:
        return
    url, key = _supabase_config()
    headers = {'Authorization': f'Bearer {key}', 'apikey': key}

    response = _session.post(
        f'{url}/storage/v1/bucket',
        headers=headers,
        json={'name': bucket_name, 'id': bucket_name, 'public': False},
        timeout=15,
    )
    if response.status_code not in (200, 201):
        bucket = _session.get(f'{url}/storage/v1/bucket/{bucket_name}', headers=headers, timeout=15)
        if bucket.status_code != 200:
            raise RuntimeError(f'Bucket {bucket_name} introuvable et non créable : {response.text}')
        if bucket.json().get('public'):
            raise RuntimeError(
                f'Le bucket {bucket_name} est public. Refus d\'y stocker des '
                'fichiers destinés à un bucket privé : passez-le en privé '
                'dans Supabase avant de réessayer.'
            )

    _private_buckets_ensured.add(bucket_name)


def _upload_to_private_bucket(bucket_name: str, data: bytes, content_type: str, extension: str, path_prefix: str = '') -> str:
    """Téléverse vers un bucket privé quelconque, retourne le CHEMIN de
    l'objet — jamais une URL. C'est à l'appelant de signer ensuite avec la
    durée qui convient à son usage (courte pour un justificatif ouvert dans
    la foulée, longue pour un avatar destiné à rester affiché des mois)."""
    filename = f'{uuid.uuid4()}{extension}'
    path = f'{path_prefix}/{filename}' if path_prefix else filename

    from core import r2
    if r2.r2_enabled():
        r2.put(r2.private_bucket(), r2.private_key(bucket_name, path), data, content_type)
        return path

    _ensure_bucket_private_generic(bucket_name)
    url, key = _supabase_config()

    response = _session.post(
        f'{url}/storage/v1/object/{bucket_name}/{path}',
        headers={
            'Authorization': f'Bearer {key}',
            'apikey': key,
            'Content-Type': content_type,
            # Les chemins sont des UUID, la collision est théorique — mais
            # l'écrasement d'une pièce déjà envoyée ne doit pas en dépendre.
            'x-upsert': 'false',
        },
        data=data,
        timeout=60,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError(f"Échec de l'upload vers {bucket_name} : {response.text}")
    return path


def _sign_private_url(bucket_name: str, path: str, ttl_seconds: int) -> str:
    """Signe une URL pour un objet d'un bucket privé quelconque.

    Sans le cache de `SupabasePrivateStorage.url()` : ces URLs sont signées
    une fois à l'upload puis stockées telles quelles (avatar_url, pièce
    jointe Firestore, document de demande de projet) — jamais re-signées à
    la lecture, donc rien à mettre en cache ici.
    """
    from core import r2
    if r2.r2_enabled():
        return r2.presign(r2.private_bucket(), r2.private_key(bucket_name, path), ttl_seconds)

    url, key = _supabase_config()
    response = _session.post(
        f'{url}/storage/v1/object/sign/{bucket_name}/{path}',
        headers={'Authorization': f'Bearer {key}', 'apikey': key},
        json={'expiresIn': ttl_seconds, 'download': True},
        timeout=15,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Impossible de signer l'URL : {response.text}")
    return f"{url}/storage/v1{response.json()['signedURL']}"


def upload_project_request_document(file, tracking_reference: str) -> str:
    """Téléverse un PDF joint à une demande de projet publique, retourne une
    URL signée valable LONG_SIGNED_URL_TTL_SECONDS.

    Rangé par référence de suivi puis par date (`{référence}/{YYYY}/{MM}/
    {DD}/{uuid}.pdf`) : un dossier se retrouve d'un coup d'œil dans Supabase
    sans avoir à interroger la base pour retrouver quel fichier appartient à
    quelle demande.
    """
    _resolve_upload_type(file, PROJECT_REQUEST_MIME_BY_EXTENSION)  # valide, lève sinon
    if file.size > MAX_PROJECT_REQUEST_FILE_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')

    path_prefix = f'{tracking_reference}/{timezone.now():%Y/%m/%d}'
    path = _upload_to_private_bucket(
        PROJECT_REQUEST_BUCKET_NAME, file.read(), 'application/pdf', '.pdf', path_prefix,
    )
    return _sign_private_url(PROJECT_REQUEST_BUCKET_NAME, path, LONG_SIGNED_URL_TTL_SECONDS)


# ---------------------------------------------------------------------------
# Pièces justificatives — bucket privé
# ---------------------------------------------------------------------------
# BUCKET_NAME est public : c'est voulu pour les visuels du site vitrine. Les
# justificatifs comptables (chèques, bordereaux, relevés bancaires) n'ont rien
# à y faire — une URL publique devinable exposerait des RIB et des montants
# clients à qui la trouve. D'où un second bucket, privé, servi uniquement par
# URL signée à durée limitée.
PRIVATE_BUCKET_NAME = 'documents'

# Durée d'une URL signée. Assez pour ouvrir ou télécharger la pièce depuis
# l'interface, trop court pour qu'un lien copié dans un e-mail reste utile.
SIGNED_URL_TTL_SECONDS = 300


def upload_project_document(file, project_id: str) -> str:
    """Téléverse un document source de projet (cahier des charges, maquette,
    contrat...) dans le bucket privé `pieces_jointes`, dossier
    `projets/{project_id}/` — retourne le CHEMIN de stockage, jamais une URL :
    voir ProjectDocument.storage_path (backend/projects/models.py) pour le
    raisonnement (une URL signée à l'upload expirerait en silence après
    LONG_SIGNED_URL_TTL_SECONDS, sans qu'aucun job ne la renouvelle)."""
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'projets/{project_id}',
    )


def upload_client_document(file, client_id: str) -> str:
    """Téléverse un document de référence client (contrat, devis, facture...)
    dans le bucket privé `pieces_jointes`, dossier `clients/{client_id}/` —
    retourne le CHEMIN de stockage, jamais une URL. Même raisonnement que
    upload_project_document : ClientDocument.file_path stockait jusqu'ici
    l'URL signée renvoyée par le upload générique (core.storage.upload_file,
    via l'endpoint pièce-jointe chat) — une URL figée qui expire en silence
    après LONG_SIGNED_URL_TTL_SECONDS (7 jours), sans qu'aucun job ne la
    renouvelle."""
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'clients/{client_id}',
    )


def upload_task_comment_attachment(file, project_id: str) -> str:
    """Téléverse une pièce jointe de commentaire de tâche, même bucket et
    même raisonnement que upload_project_document — dossier
    `projets/{project_id}/commentaires/`."""
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'projets/{project_id}/commentaires',
    )


def upload_disbursement_quote(file, request_id: str) -> str:
    """Téléverse un devis joint à un besoin (finance.DisbursementQuote) —
    même bucket et même raisonnement que upload_project_document, dossier
    `besoins/{request_id}/`."""
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'besoins/{request_id}',
    )


def sign_private_path(path: str, ttl_seconds: int = SIGNED_URL_TTL_SECONDS) -> str:
    """Signe à la demande un chemin du bucket `pieces_jointes` — pour tout
    objet dont le chemin (pas une URL) est gardé en base, comme
    ProjectDocument.storage_path, pour pouvoir le resigner indéfiniment
    plutôt que de dépendre d'une URL figée à l'upload."""
    return _sign_private_url(ATTACHMENTS_BUCKET_NAME, path, ttl_seconds)

# Type MIME deduit de l'extension, cote serveur. `UploadedFile.content_type`
# est l'en-tete multipart envoye par le client : Django ne le valide pas et
# ne le derive pas du contenu. Le repercuter tel quel vers Supabase laissait
# televerser un fichier nomme « facture.pdf » — seule chose que verifie
# FileExtensionValidator — annonce en text/html et contenant du script. Le
# lien signe le servait alors en text/html, et le script s'executait sur
# l'origine Supabase du projet.
#
# La table vit dans core.models, d'ou le validateur d'extensions se deduit :
# une extension est autorisee parce qu'on sait la servir sans risque, pas
# l'inverse. Import differe pour ne pas charger les modeles a l'import de ce
# module (storage est importe tot, models ne l'est pas encore partout).
def _mime_for_extension(extension: str) -> str:
    from core.models import DOCUMENT_ATTACHMENT_MIME_BY_EXTENSION

    return DOCUMENT_ATTACHMENT_MIME_BY_EXTENSION.get(
        extension, 'application/octet-stream',
    )

_private_bucket_ensured = False


def _ensure_private_bucket() -> None:
    global _private_bucket_ensured
    if _private_bucket_ensured:
        return
    url, key = _supabase_config()
    headers = {'Authorization': f'Bearer {key}', 'apikey': key}

    response = _session.post(
        f'{url}/storage/v1/bucket',
        headers=headers,
        json={'name': PRIVATE_BUCKET_NAME, 'id': PRIVATE_BUCKET_NAME, 'public': False},
        timeout=15,
    )

    if response.status_code not in (200, 201):
        # Un 400 « already exists » est le cas nominal au 2e appel. Mais un
        # bucket preexistant n'est pas forcement prive : s'il a ete cree a la
        # main ou par un autre outil avec public=true, tous les justificatifs
        # comptables partiraient dans un bucket dont Supabase autorise
        # l'enumeration sans authentification — les chemins en UUID ne
        # protegent plus rien face a un listing. Rien dans l'application ne
        # le signalerait : l'upload reussit, l'URL signee fonctionne.
        # On verifie donc l'etat reel avant de continuer.
        bucket = _session.get(
            f'{url}/storage/v1/bucket/{PRIVATE_BUCKET_NAME}',
            headers=headers,
            timeout=15,
        )
        if bucket.status_code != 200:
            raise RuntimeError(
                f'Bucket {PRIVATE_BUCKET_NAME} introuvable et non creable : '
                f'{response.text}'
            )
        if bucket.json().get('public'):
            raise RuntimeError(
                f'Le bucket {PRIVATE_BUCKET_NAME} est public. Refus de '
                'stocker des pieces justificatives comptables dans un bucket '
                'public : passez-le en prive dans Supabase avant de reessayer.'
            )

    _private_bucket_ensured = True


class SupabasePrivateStorage(Storage):
    """Backend de stockage Django adossé au bucket privé Supabase.

    Le stockage par défaut du projet est FileSystemStorage, et l'hébergement
    (Render) a un disque éphémère : une pièce justificative écrite sur disque
    disparaît au déploiement suivant. Pour des documents à valeur probante
    comptable, c'est une perte de données, pas une gêne.

    Implémenté comme un Storage plutôt qu'en appelant l'upload depuis la vue
    pour que le FileField continue de fonctionner normalement — validateurs,
    admin Django, `.url`, suppression en cascade.
    """

    def _open(self, name, mode='rb'):
        from core import r2
        if r2.r2_enabled():
            try:
                return File(io.BytesIO(r2.get(r2.private_bucket(), r2.private_key(PRIVATE_BUCKET_NAME, name))), name=name)
            except Exception:
                raise FileNotFoundError(name)
        url, key = _supabase_config()
        response = _session.get(
            f'{url}/storage/v1/object/{PRIVATE_BUCKET_NAME}/{name}',
            headers={'Authorization': f'Bearer {key}', 'apikey': key},
            timeout=30,
        )
        if response.status_code != 200:
            raise FileNotFoundError(name)
        return File(io.BytesIO(response.content), name=name)

    def _save(self, name, content):
        # Le nom vient du fichier envoyé par l'utilisateur : on ne le
        # réutilise pas comme chemin. Un UUID écarte d'un coup la traversée
        # de répertoire, les collisions et l'écrasement d'une pièce
        # existante par un homonyme.
        extension = os.path.splitext(name)[1].lower()
        path = f'{uuid.uuid4()}{extension}'

        from core import r2
        if r2.r2_enabled():
            content.seek(0)
            r2.put(
                r2.private_bucket(), r2.private_key(PRIVATE_BUCKET_NAME, path), content.read(),
                _mime_for_extension(extension),
            )
            return path

        _ensure_private_bucket()
        url, key = _supabase_config()

        content.seek(0)
        response = _session.post(
            f'{url}/storage/v1/object/{PRIVATE_BUCKET_NAME}/{path}',
            headers={
                'Authorization': f'Bearer {key}',
                'apikey': key,
                # Derive de l'extension, jamais de content.content_type :
                # voir _mime_for_extension.
                'Content-Type': _mime_for_extension(extension),
                # Interdit d'ecraser un objet existant. Les chemins sont des
                # UUID donc la collision est theorique, mais l'ecrasement
                # d'une piece comptable ne doit pas dependre de ca.
                'x-upsert': 'false',
            },
            data=content.read(),
            timeout=60,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Échec de l'upload du justificatif : {response.text}")
        return path

    def delete(self, name):
        from core import r2
        if r2.r2_enabled():
            r2.delete(r2.private_bucket(), r2.private_key(PRIVATE_BUCKET_NAME, name))
            return
        url, key = _supabase_config()
        _session.delete(
            f'{url}/storage/v1/object/{PRIVATE_BUCKET_NAME}/{name}',
            headers={'Authorization': f'Bearer {key}', 'apikey': key},
            timeout=15,
        )

    def exists(self, name):
        # Toujours False : les chemins sont des UUID générés dans _save, donc
        # jamais en collision. Répondre autrement obligerait à un aller-retour
        # réseau à chaque upload pour une question déjà tranchée.
        return False

    def size(self, name):
        from core import r2
        if r2.r2_enabled():
            return r2.size(r2.private_bucket(), r2.private_key(PRIVATE_BUCKET_NAME, name))
        url, key = _supabase_config()
        response = _session.head(
            f'{url}/storage/v1/object/{PRIVATE_BUCKET_NAME}/{name}',
            headers={'Authorization': f'Bearer {key}', 'apikey': key},
            timeout=15,
        )
        return int(response.headers.get('Content-Length', 0))

    def url(self, name):
        """URL signée, valable SIGNED_URL_TTL_SECONDS.

        Mise en cache un peu moins longtemps que sa validite. Signer est un
        aller-retour HTTP bloquant, et le serializer appelle cette methode
        une fois par piece affichee : sans cache, lister dix justificatifs
        coutait dix allers-retours en serie, refaits a chaque rafraichissement
        de l'ecran. Le cache les ramene a un par fichier et par fenetre.
        """
        from core import r2
        if r2.r2_enabled():
            # Signature locale (aucun appel réseau) : pas besoin de cache.
            return r2.presign(r2.private_bucket(), r2.private_key(PRIVATE_BUCKET_NAME, name), SIGNED_URL_TTL_SECONDS)

        from django.core.cache import cache, caches
        cache_key = f'supabase:signed-url:{name}'
        # Mémoire du processus d'abord (aucune commande Upstash), puis Redis.
        cached = caches['local'].get(cache_key) or cache.get(cache_key)
        if cached:
            caches['local'].set(cache_key, cached, 300)
            return cached

        url, key = _supabase_config()
        response = _session.post(
            f'{url}/storage/v1/object/sign/{PRIVATE_BUCKET_NAME}/{name}',
            headers={'Authorization': f'Bearer {key}', 'apikey': key},
            # `download` fait repondre Supabase en Content-Disposition:
            # attachment. Defense en profondeur derriere MIME_BY_EXTENSION :
            # un fichier telecharge ne s'execute pas dans la page, meme si
            # son type venait a etre errone.
            json={'expiresIn': SIGNED_URL_TTL_SECONDS, 'download': True},
            timeout=15,
        )
        if response.status_code != 200:
            raise RuntimeError(f"Impossible de signer l'URL du justificatif : {response.text}")

        signed = f"{url}/storage/v1{response.json()['signedURL']}"
        # Marge de 60 s : une URL servie juste avant l'expiration du cache
        # doit rester valable le temps que le navigateur la suive.
        cache.set(cache_key, signed, SIGNED_URL_TTL_SECONDS - 60)
        caches['local'].set(cache_key, signed, 300)
        return signed



def upload_lead_document(file, lead_id: str) -> str:
    """Document joint à un lead (tunnel commercial) : bucket privé
    `pieces_jointes`, dossier `leads/{lead_id}/`. Retourne le CHEMIN — le
    lien de consultation est signé à chaque lecture (voir
    marketing.serializers.LeadSerializer), jamais figé en base."""
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'leads/{lead_id}',
    )


# Anciennes URLs signées figées en base (ex. PDF du formulaire public de
# demande de projet) : elles expirent au bout de 7 jours. On les re-signe
# à la lecture, mais seulement sous un préfixe EXACT fourni par l'appelant
# (le dossier propre à l'objet), sur l'hôte Supabase configuré : le chemin
# lu dans l'URL n'est jamais une autorisation en soi, sans quoi une URL
# fabriquée ferait signer n'importe quel fichier privé.
_SIGNED_URL_RE = re.compile(r'^(https://[^/]+)/storage/v1/object/sign/([^/?#]+)/([^?#]+)')


def resign_stored_url(stored_url: str, bucket_name: str, allowed_prefix: str,
                      ttl_seconds: int = SIGNED_URL_TTL_SECONDS) -> str:
    """Lien frais pour une URL signée stockée en base, si elle désigne un
    objet de `bucket_name` sous `allowed_prefix` ; sinon l'URL d'origine."""
    import posixpath
    from urllib.parse import unquote
    if not allowed_prefix or not allowed_prefix.endswith('/'):
        return stored_url
    match = _SIGNED_URL_RE.match(stored_url or '')
    if not match:
        return stored_url
    host, bucket, raw_path = match.groups()
    configured = (os.environ.get('SUPABASE_URL') or '').rstrip('/')
    if not configured or host != configured or bucket != bucket_name:
        return stored_url
    path = unquote(raw_path)
    if '%' in path or '\\' in path or path != posixpath.normpath(path) or '..' in path.split('/'):
        return stored_url
    if not path.startswith(allowed_prefix):
        return stored_url
    try:
        return _sign_private_url(bucket, path, ttl_seconds)
    except Exception:
        return stored_url



def upload_chat_attachment(file, room_id: str) -> str:
    """Pièce jointe de messagerie : bucket privé `pieces_jointes`, dossier
    `chat-attachments/{room_id}/`. Retourne le CHEMIN : le lien est signé à
    chaque ouverture, après vérification de l'accès au salon — un fichier
    partagé reste consultable sans limite de durée, jamais par un tiers."""
    if not CHAT_ID_RE.fullmatch(room_id or ''):
        raise ValidationError('Salon invalide.')
    extension, content_type = _resolve_upload_type(file, ADMIN_ATTACHMENT_MIME_BY_EXTENSION)
    if file.size > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, file.read(), content_type, extension, f'chat-attachments/{room_id}',
    )


# Identifiants Firestore (salon, message) acceptés dans un chemin : liste
# blanche stricte, jamais de « / », « . », « % » ni d'espace.
CHAT_ID_RE = re.compile(r'[A-Za-z0-9_-]{1,128}')
_UUID_FILE = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.[a-z0-9]{1,8}'


def is_room_attachment_path(path: str, room_id: str) -> bool:
    """Chemin exact d'une pièce de messagerie rangée dans ce salon."""
    return bool(CHAT_ID_RE.fullmatch(room_id or '')) and bool(
        re.fullmatch(rf'chat-attachments/{re.escape(room_id)}/{_UUID_FILE}', path or '')
    )


def legacy_chat_attachment_path(stored_url: str) -> str | None:
    """Chemin d'une ancienne pièce (dossier plat, avant le rangement par
    salon) extrait d'une URL signée de notre stockage, ou None."""
    from urllib.parse import unquote
    match = _SIGNED_URL_RE.match(stored_url or '')
    configured = (os.environ.get('SUPABASE_URL') or '').rstrip('/')
    if not match or not configured or match.group(1) != configured or match.group(2) != ATTACHMENTS_BUCKET_NAME:
        return None
    path = unquote(match.group(3))
    return path if re.fullmatch(rf'chat-attachments/{_UUID_FILE}', path) else None


def copy_chat_attachment(source_path: str, to_room_id: str, content_type: str) -> str:
    """Copie une pièce de messagerie dans le dossier d'un autre salon
    (transfert d'un message). L'appelant a vérifié l'accès aux deux salons et
    que `source_path` est bien une pièce du salon d'origine. Retourne le
    nouveau CHEMIN."""
    import posixpath
    if not CHAT_ID_RE.fullmatch(to_room_id or ''):
        raise ValidationError('Salon invalide.')
    extension = posixpath.splitext(source_path)[1].lower()
    signed = _sign_private_url(ATTACHMENTS_BUCKET_NAME, source_path, 120)
    response = _session.get(signed, timeout=60)
    if response.status_code != 200:
        raise RuntimeError('Pièce jointe introuvable.')
    if len(response.content) > MAX_ATTACHMENT_SIZE:
        raise ValidationError('Le fichier dépasse la taille maximale autorisée (15 Mo).')
    return _upload_to_private_bucket(
        ATTACHMENTS_BUCKET_NAME, response.content, content_type or _mime_for_extension(extension.lstrip('.')),
        extension, f'chat-attachments/{to_room_id}',
    )
