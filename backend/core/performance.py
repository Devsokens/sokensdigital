"""Allègement de la charge (offre gratuite Render + Supabase + Upstash).

1. **Compteur de changements.** Chaque écriture en base (création,
   modification, suppression) incrémente un compteur gardé en mémoire. Les
   écrans de l'admin interrogent GET /api/v1/changes/ (réponse immédiate,
   sans base de données ni Redis) et ne rechargent leurs données que si le
   compteur a bougé — au lieu de tout recharger toutes les 30 s.

   Le compteur vit dans le processus : gunicorn tourne donc avec UN seul
   processus et plusieurs threads (voir entrypoint.sh). Au redémarrage, un
   nouvel identifiant de démarrage change la version, et les écrans font une
   actualisation, ce qui est voulu (déploiement, réveil du serveur).

2. **Journal des requêtes lentes.** Toute requête de plus de
   SLOW_REQUEST_MS, ou de plus de MANY_QUERIES requêtes SQL, est écrite dans
   les logs (Render) avec sa durée et son nombre de requêtes : c'est la
   liste des points à optimiser, mesurée en production plutôt que devinée.
"""
import logging
import threading
import time
import uuid

from django.db import connection
from django.db.models.signals import m2m_changed, post_delete, post_save
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger('performance')

BOOT_ID = uuid.uuid4().hex[:8]
_counter = 0
# Compteur par module (app Django : finance, treasury…) : un écran qui
# n'affiche que la caisse ne se recharge que si la trésorerie a changé.
_scopes: dict[str, int] = {}
_lock = threading.Lock()

# Écritures qui ne changent rien à ce qu'affichent les écrans.
IGNORED_MODELS = {
    'auditlog', 'session', 'accessattempt', 'accesslog', 'accessfailurelog', 'migration',
}

SLOW_REQUEST_MS = 800
MANY_QUERIES = 40


def _bump(sender, **kwargs):
    global _counter
    if sender._meta.model_name in IGNORED_MODELS:
        return
    app = sender._meta.app_label
    with _lock:
        _counter += 1
        _scopes[app] = _scopes.get(app, 0) + 1


def connect_change_signals():
    post_save.connect(_bump, dispatch_uid='performance-change-save')
    post_delete.connect(_bump, dispatch_uid='performance-change-delete')
    m2m_changed.connect(_bump, dispatch_uid='performance-change-m2m')


def current_version() -> str:
    return f'{BOOT_ID}-{_counter}'


@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([])
def changes(request):
    """Version des données : change à chaque écriture. Public et sans
    contenu (un simple compteur), pour rester gratuit à interroger."""
    with _lock:
        scopes = {app: f'{BOOT_ID}-{n}' for app, n in _scopes.items()}
    response = Response({'v': current_version(), 'b': BOOT_ID, 's': scopes})
    response['Cache-Control'] = 'no-store'
    return response


class SlowRequestLogMiddleware:
    """Écrit dans les logs les requêtes lentes ou trop bavardes en SQL."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        counter = {'n': 0, 'ms': 0.0}

        def wrapper(execute, sql, params, many, context):
            start = time.perf_counter()
            try:
                return execute(sql, params, many, context)
            finally:
                counter['n'] += 1
                counter['ms'] += (time.perf_counter() - start) * 1000

        start = time.perf_counter()
        with connection.execute_wrapper(wrapper):
            response = self.get_response(request)
        total_ms = (time.perf_counter() - start) * 1000
        if total_ms > SLOW_REQUEST_MS or counter['n'] > MANY_QUERIES:
            logger.warning(
                'SLOW %s %s -> %s en %.0f ms (%d requêtes SQL, %.0f ms en base)',
                request.method, request.path, getattr(response, 'status_code', '?'),
                total_ms, counter['n'], counter['ms'],
            )
        return response
