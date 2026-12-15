"""Journal d'activité automatique.

`AuditActivityMiddleware` enregistre dans `AuditLog` chaque écriture réussie
de l'API (création, modification, suppression, action métier comme valider,
rapprocher, envoyer…) faite par un utilisateur connecté : auteur, son
département (figé), module, type et identifiant de l'objet, libellé lisible
quand la réponse en donne un. Le corps de la requête n'est jamais stocké
(données sensibles). Les appels techniques fréquents (accusés de lecture de
la messagerie, compteur de changements, tâches planifiées, appareils push,
pages publiques) sont exclus.

La requête en cours est aussi exposée (thread-local) pour que
`LoggedModel.delete()` attribue ses traces de suppression à l'auteur.
"""

import logging
import threading

logger = logging.getLogger(__name__)

_state = threading.local()

WRITE_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}
METHOD_ACTIONS = {'POST': 'CREATION', 'PUT': 'MODIFICATION', 'PATCH': 'MODIFICATION', 'DELETE': 'SUPPRESSION'}
MODULES = {
    'finance': 'finance', 'treasury': 'tresorerie', 'marketing': 'marketing', 'services': 'abonnements',
    'procurement': 'achats', 'projects': 'projets', 'hr': 'rh', 'support': 'support',
}
EXCLUDED_FRAGMENTS = (
    '/chat/', '/changes/', '/cron/', '/push', '/notifications', '/public/', '/auth/token', '/health',
)
LABEL_KEYS = ('number', 'reference', 'title', 'name', 'full_name', 'subject', 'email', 'label')


def current_request():
    return getattr(_state, 'request', None)


def current_user():
    request = current_request()
    user = getattr(request, 'user', None) if request is not None else None
    if user is None or getattr(user, 'is_anonymous', True):
        return None
    return user


def mark_logged(request):
    if request is not None:
        request._audit_logged = True


def module_for_path(path: str) -> str:
    parts = [p for p in path.split('/') if p]
    # /api/v1/<module>/...
    segment = parts[2] if len(parts) > 2 and parts[:2] == ['api', 'v1'] else ''
    return MODULES.get(segment, 'plateforme')


def _readable_label(data):
    if not isinstance(data, dict):
        return ''
    for key in LABEL_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:200]
    first, last = data.get('first_name'), data.get('last_name')
    if isinstance(first, str) or isinstance(last, str):
        return f'{first or ""} {last or ""}'.strip()[:200]
    return ''


def _entity_type(match):
    cls = getattr(getattr(match, 'func', None), 'cls', None)
    queryset = getattr(cls, 'queryset', None)
    model = getattr(queryset, 'model', None)
    if model is not None:
        return model.__name__
    return cls.__name__.replace('ViewSet', '').replace('View', '') if cls else 'Inconnu'


def _action_name(request, match):
    url_name = getattr(match, 'url_name', '') or ''
    # Action métier d'un ViewSet (…-validate, …-reconcile) : son nom.
    if url_name and not url_name.endswith(('-list', '-detail')) and '-' in url_name:
        cls = getattr(getattr(match, 'func', None), 'cls', None)
        if cls is not None and hasattr(cls, 'get_extra_actions'):
            suffix = url_name.rsplit('-', 1)[-1]
            return suffix.upper().replace('_', ' ')[:100]
    return METHOD_ACTIONS.get(request.method, request.method)


class AuditActivityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _state.request = request
        try:
            response = self.get_response(request)
        finally:
            _state.request = None
        if request.method in WRITE_METHODS and response.status_code < 400:
            try:
                self._log(request, response)
            except Exception:  # le journal ne doit jamais casser la requête
                logger.exception('Journal d\'activité : échec de l\'enregistrement')
        return response

    def _log(self, request, response):
        path = request.path
        if not path.startswith('/api/') or any(f in path for f in EXCLUDED_FRAGMENTS):
            return
        user = getattr(request, 'user', None)
        if user is None or getattr(user, 'is_anonymous', True):
            return
        if request.method == 'DELETE' and getattr(request, '_audit_logged', False):
            return  # déjà tracé (avec les données supprimées) par LoggedModel.delete
        match = getattr(request, 'resolver_match', None)
        data = getattr(response, 'data', None)
        entity_id = ''
        if match is not None:
            entity_id = str(match.kwargs.get('pk') or match.kwargs.get('id') or match.kwargs.get('slug') or '')
        if not entity_id and isinstance(data, dict) and data.get('id'):
            entity_id = str(data['id'])
        from core.models import AuditLog
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        ip = forwarded.split(',')[0].strip() if forwarded else request.META.get('REMOTE_ADDR')
        AuditLog.objects.log_action(
            user,
            _action_name(request, match),
            _entity_type(match),
            entity_id,
            details={'auto': True, 'method': request.method, 'path': path[:300], 'label': _readable_label(data)},
            ip_address=ip or None,
            module=module_for_path(path),
        )
