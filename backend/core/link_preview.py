"""Aperçu d'un lien partagé dans la messagerie (titre, description, image,
site), comme sur les applications de messagerie.

Le serveur va lire la page : c'est une requête sortante déclenchée par un
utilisateur, donc protégée contre le SSRF :
- http/https uniquement, ports 80/443 ;
- l'hôte est résolu et TOUTES ses adresses doivent être publiques (pas de
  loopback, réseau privé, lien local, métadonnées cloud, multicast…), et la
  connexion se fait sur l'adresse ainsi validée, au moment même de la
  connexion (pas de rebinding DNS entre la vérification et la connexion) ;
- redirections suivies à la main (3 au plus), chacune revérifiée ;
- 4 s de délai, 512 Ko lus au plus, HTML uniquement ;
- aucun cookie ni identifiant envoyé ; résultat mis en cache 24 h.
"""
import hashlib
import html
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

import requests
from django.core.cache import cache
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

MAX_BYTES = 512 * 1024
TIMEOUT = 4
MAX_REDIRECTS = 3
CACHE_TTL = 24 * 3600
USER_AGENT = 'Mozilla/5.0 (compatible; SokensLinkPreview/1.0)'
# Robot d'aperçu reconnu par Facebook, Instagram et la plupart des réseaux :
# ils lui servent leurs balises Open Graph (titre, image) sans JavaScript.
SOCIAL_USER_AGENT = 'facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)'

# Réseaux exposant un oEmbed public (sans compte) : titre, auteur, miniature.
OEMBED = {
    'tiktok.com': 'https://www.tiktok.com/oembed?url={url}',
    'youtube.com': 'https://www.youtube.com/oembed?format=json&url={url}',
    'youtu.be': 'https://www.youtube.com/oembed?format=json&url={url}',
    'vimeo.com': 'https://vimeo.com/api/oembed.json?url={url}',
    'twitter.com': 'https://publish.twitter.com/oembed?omit_script=1&url={url}',
    'x.com': 'https://publish.twitter.com/oembed?omit_script=1&url={url}',
    'soundcloud.com': 'https://soundcloud.com/oembed?format=json&url={url}',
}
SOCIAL_SITES = {
    'tiktok.com': 'TikTok', 'facebook.com': 'Facebook', 'fb.watch': 'Facebook', 'instagram.com': 'Instagram',
    'youtube.com': 'YouTube', 'youtu.be': 'YouTube', 'x.com': 'X', 'twitter.com': 'X', 'linkedin.com': 'LinkedIn',
    'vimeo.com': 'Vimeo', 'snapchat.com': 'Snapchat', 'pinterest.com': 'Pinterest', 'threads.net': 'Threads',
    'wa.me': 'WhatsApp', 'whatsapp.com': 'WhatsApp', 't.me': 'Telegram', 'soundcloud.com': 'SoundCloud',
}


def _site_key(host: str, table: dict) -> str | None:
    host = (host or '').lower().removeprefix('www.').removeprefix('m.')
    for domain in table:
        if host == domain or host.endswith('.' + domain):
            return domain
    return None


class UnsafeURL(ValueError):
    pass


def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise UnsafeURL('Adresse non prise en charge.')
    if parsed.username or parsed.password:
        raise UnsafeURL('Adresse non prise en charge.')
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    if port not in (80, 443):
        raise UnsafeURL('Port non autorisé.')
    try:
        infos = socket.getaddrinfo(parsed.hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeURL('Site introuvable.') from exc
    if not infos:
        raise UnsafeURL('Site introuvable.')
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURL('Adresse interne refusée.')


def _public_address(host: str, port: int) -> tuple:
    """Résout l'hôte et renvoie une adresse publique à laquelle se
    connecter ; refuse si UNE des adresses annoncées est interne."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeURL('Site introuvable.') from exc
    if not infos:
        raise UnsafeURL('Site introuvable.')
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeURL('Adresse interne refusée.')
    return infos[0][4]


class _PinnedConnectionMixin:
    """Anti-rebinding DNS : la résolution, la vérification et la connexion
    se font ici, en une fois, sur la MÊME adresse — le socket ne peut pas
    se connecter à une autre adresse que celle qui vient d'être validée.
    Le TLS garde le nom d'hôte d'origine (SNI et vérification du
    certificat inchangés)."""

    def _new_conn(self):
        address = _public_address(self._dns_host, self.port)
        return socket.create_connection(address[:2], timeout=TIMEOUT)


class _PinnedHTTPConnection(_PinnedConnectionMixin, HTTPConnection):
    pass


class _PinnedHTTPSConnection(_PinnedConnectionMixin, HTTPSConnection):
    pass


class _PinnedHTTPPool(HTTPConnectionPool):
    ConnectionCls = _PinnedHTTPConnection


class _PinnedHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _PinnedHTTPSConnection


class _PinnedAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {'http': _PinnedHTTPPool, 'https': _PinnedHTTPSPool}


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # pas de proxy implicite
    adapter = _PinnedAdapter(max_retries=0)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    return session


def _meta(html_text: str, *names: str) -> str:
    for name in names:
        for pattern in (
            rf'<meta[^>]+(?:property|name)=["\']{re.escape(name)}["\'][^>]*content=["\']([^"\']*)["\']',
            rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']{re.escape(name)}["\']',
        ):
            match = re.search(pattern, html_text, re.IGNORECASE)
            if match and match.group(1).strip():
                return html.unescape(match.group(1).strip())
    return ''


def _fetch(url: str, user_agent: str = USER_AGENT, accept_json: bool = False) -> tuple[str, str]:
    """Renvoie (url finale, début du HTML ou du JSON)."""
    session = _session()
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(current)
        response = session.get(
            current, timeout=TIMEOUT, allow_redirects=False, stream=True,
            headers={'User-Agent': user_agent,
                     'Accept': 'application/json' if accept_json else 'text/html,application/xhtml+xml',
                     'Accept-Language': 'fr-FR,fr;q=0.9,en;q=0.8'},
        )
        if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get('Location')
            response.close()
            if not location:
                break
            current = urljoin(current, location)
            continue
        if response.status_code >= 400:
            response.close()
            raise UnsafeURL('Page indisponible.')
        content_type = response.headers.get('Content-Type', '')
        if ('json' if accept_json else 'html') not in content_type.lower():
            response.close()
            return current, ''
        body = b''
        for chunk in response.iter_content(16384):
            body += chunk
            if len(body) >= MAX_BYTES:
                break
        response.close()
        encoding = response.encoding or 'utf-8'
        return current, body.decode(encoding, errors='replace')
    raise UnsafeURL('Trop de redirections.')


def _oembed(url: str, host: str) -> dict | None:
    import json
    from urllib.parse import quote
    domain = _site_key(host, OEMBED)
    if not domain:
        return None
    try:
        _, body = _fetch(OEMBED[domain].format(url=quote(url, safe='')), accept_json=True)
        data = json.loads(body) if body else {}
    except Exception:
        return None
    title = data.get('title') or ''
    author = data.get('author_name') or ''
    if not title and data.get('html'):
        # X/Twitter : le texte du tweet est dans le HTML d'intégration.
        title = re.sub(r'<[^>]+>', ' ', data['html'])
    thumb = data.get('thumbnail_url') or ''
    return {
        'title': ' '.join(html.unescape(title).split())[:200],
        'description': f'{author}' if author else '',
        'image': thumb if thumb.startswith('https://') else '',
        'site': data.get('provider_name') or SOCIAL_SITES.get(domain, domain),
    }


def get_link_preview(url: str) -> dict:
    url = (url or '').strip()[:2000]
    key = 'linkpreview:' + hashlib.sha256(url.encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached
    _check_url(url)
    host = urlparse(url).hostname or ''
    social = _site_key(host, SOCIAL_SITES)
    embedded = _oembed(url, host)
    if embedded and embedded['title']:
        preview = {'url': url, 'platform': SOCIAL_SITES.get(social or '', ''), **embedded}
        cache.set(key, preview, CACHE_TTL)
        return preview
    try:
        final_url, page = _fetch(url, SOCIAL_USER_AGENT if social else USER_AGENT)
    except UnsafeURL:
        if not social:
            raise
        final_url, page = url, ''  # réseau qui refuse les robots : carte minimale
    host = urlparse(final_url).hostname or ''
    title = _meta(page, 'og:title', 'twitter:title')
    if not title:
        match = re.search(r'<title[^>]*>(.*?)</title>', page, re.IGNORECASE | re.DOTALL)
        title = html.unescape(match.group(1).strip()) if match else ''
    image = _meta(page, 'og:image', 'og:image:url', 'twitter:image')
    if image:
        image = urljoin(final_url, image)
        if urlparse(image).scheme != 'https':
            image = ''  # pas d'image en clair dans une page servie en HTTPS
    preview = {
        'url': final_url,
        'platform': SOCIAL_SITES.get(social or '', ''),
        'site': _meta(page, 'og:site_name') or SOCIAL_SITES.get(social or '', '') or host.removeprefix('www.'),
        'title': ' '.join(title.split())[:200],
        'description': ' '.join(_meta(page, 'og:description', 'twitter:description', 'description').split())[:300],
        'image': image[:1000],
    }
    cache.set(key, preview, CACHE_TTL)
    return preview
