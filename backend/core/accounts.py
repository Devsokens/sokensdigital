"""Suppression du compte plateforme d'une personne.

Le compte (connexion Firebase + profil Firestore + rôles) est supprimé ; la
ligne `User` Django est conservée, car elle porte l'identité de la fiche
employé et tout l'historique rattaché à ce user_id (audit log, besoins
validés, timesheets…). Une vraie suppression de la ligne casserait ces
liens, ou supprimerait la fiche employé en cascade.

Utilisé par la suppression d'un utilisateur (la fiche employé reste) et par
la suppression d'un employé (son compte part avec lui).
"""

import logging

from django.db import transaction
from django.utils import timezone

from core.firestore_client import delete_profile, invalidate_role_cache
from core.models import AuditLog

logger = logging.getLogger(__name__)


class AccountDeletionError(Exception):
    """Le compte Firebase n'a pas pu être supprimé — rien n'a été modifié."""


def delete_platform_account(user, actor=None, ip_address=None):
    if user.account_deleted_at:
        return
    old_uid = user.firebase_uid
    from projects.models import Project
    project_ids = set(
        Project.objects.filter(memberships__user=user).values_list('id', flat=True)
    ) | set(Project.objects.filter(lead_project_manager=user).values_list('id', flat=True))

    if user.firebase_uid:
        from firebase_admin import auth as firebase_auth

        # Firebase d'abord : si la connexion ne peut pas être coupée, on ne
        # marque rien comme supprimé côté Django (sinon la personne pourrait
        # encore se connecter avec un compte présenté comme supprimé).
        try:
            firebase_auth.delete_user(user.firebase_uid)
        except firebase_auth.UserNotFoundError:
            pass
        except Exception as exc:
            logger.exception('Suppression Firebase impossible pour %s', user.firebase_uid)
            raise AccountDeletionError('Le compte de connexion n\'a pas pu être supprimé.') from exc
        try:
            delete_profile(user.firebase_uid)
        except Exception:
            # Profil orphelin sans compte de connexion : sans conséquence
            # pour l'accès, journalisé pour nettoyage.
            logger.exception('Suppression du profil Firestore impossible pour %s', user.firebase_uid)
        invalidate_role_cache(user.firebase_uid)

    with transaction.atomic():
        user.firebase_uid = None
        user.is_active = False
        user.is_gerant = False
        user.is_rcf = False
        user.permission_overrides = {}
        user.account_deleted_at = timezone.now()
        user.save(update_fields=[
            'firebase_uid', 'is_active', 'is_gerant', 'is_rcf', 'permission_overrides', 'account_deleted_at',
        ])
        user.roles.clear()
        # Retrait complet de l'application : plus membre d'aucun projet,
        # plus d'épingles ni d'appareils de notification push.
        from projects.models import ProjectMember
        ProjectMember.objects.filter(user=user).delete()
        user.pinned_projects.clear()
        # Plus chef d'aucun projet : le Super-Admin en désignera un autre.
        led = list(Project.objects.filter(lead_project_manager=user).values_list('id', flat=True))
        if led:
            Project.objects.filter(id__in=led).update(lead_project_manager=None)
        from core.models import PushDevice
        PushDevice.objects.filter(user=user).delete()
        AuditLog.objects.log_action(
            user=actor,
            action='USER_ACCOUNT_DELETE',
            entity_type='User',
            entity_id=str(user.pk),
            details={
                'name': f'{user.first_name} {user.last_name}'.strip(),
                'projects_left': [str(pid) for pid in project_ids],
                'projects_without_lead': [str(pid) for pid in led],
            },
            ip_address=ip_address,
        )
    if old_uid and project_ids:
        transaction.on_commit(lambda: _remove_from_project_rooms(old_uid, project_ids))


def _remove_from_project_rooms(uid, project_ids):
    """Salons de projet (Firestore) : membres recalculés sans la personne, et
    son uid retiré des membres ajoutés à la main. Au mieux : un échec est
    journalisé (le compte de connexion est déjà supprimé)."""
    from core.firestore_client import set_chat_room_members, update_chat_room_extra_members
    from projects.models import Project
    for project in Project.objects.filter(id__in=project_ids).select_related('lead_project_manager'):
        room_id = f'project-{project.id}'
        try:
            uids = set()
            if project.lead_project_manager_id and project.lead_project_manager.firebase_uid:
                uids.add(project.lead_project_manager.firebase_uid)
            for member in project.memberships.select_related('user'):
                if member.user.firebase_uid:
                    uids.add(member.user.firebase_uid)
            set_chat_room_members(room_id, list(uids))
            update_chat_room_extra_members(room_id, remove=[uid])
        except Exception:
            logger.exception('Salon %s : retrait de %s impossible', room_id, uid)
