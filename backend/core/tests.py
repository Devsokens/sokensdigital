import io
from core.permissions import has_role
from unittest.mock import MagicMock, Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from core.models import AuditLog, Department, Role, User
from core.constants import (
    ROLE_SUPER_ADMIN,
    ROLE_RESPONSABLE_ADMINISTRATIF,
    ROLE_DEVELOPER,
    ROLE_COMMERCIAL,
    ROLE_PROJECT_MANAGER,
    ROLE_RESPONSABLE_MARKETING_COM,
    ROLE_COMPTABLE,
    ROLE_CAISSIER,
)


def _give_role(user, name):
    """Legacy tests set user.firestore_role (dynamic attribute, read by the
    old Firestore-backed auth flow). RBAC is Django-side now (user.roles,
    core.permissions.has_role) — this helper does the equivalent via a
    real Role row instead."""
    role, _ = Role.objects.get_or_create(name=name)
    user.roles.add(role)
    return role



class FirebaseAuthenticationTests(APITestCase):
    """Exercice core.authentication.FirebaseAuthentication directement (pas
    via force_authenticate) — verify_id_token est mocké, tout le reste est
    le vrai code de résolution/provisioning."""

    def _request_with_token(self, token='fake-token'):
        return APIClient().get('/api/v1/auth/me/', HTTP_AUTHORIZATION=f'Bearer {token}')

    @patch('core.authentication.auth.verify_id_token')
    def test_preprovisioned_user_is_linked_by_email_hash(self, mock_verify):
        # Compte créé à l'avance (bootstrap_admin, ProvisionUserView...)
        # sans firebase_uid encore renseigné — premier login doit le lier.
        user = User.objects.create(email='preprovisioned@sokensdigital.com', first_name='Ada')
        self.assertIsNone(user.firebase_uid)
        mock_verify.return_value = {'uid': 'firebase-uid-123', 'email': 'preprovisioned@sokensdigital.com'}

        response = self._request_with_token()

        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.firebase_uid, 'firebase-uid-123')

    @patch('core.authentication.auth.verify_id_token')
    def test_unprovisioned_email_is_rejected_not_auto_created(self, mock_verify):
        # Sécurité (audit 2026-08, finding C1) : un token Firebase valide
        # pour une adresse SANS compte Django pré-provisionné ne doit
        # jamais créer silencieusement un User actif — sinon n'importe qui
        # capable de s'inscrire côté Firebase Auth (self-signup, indépendant
        # des Firestore rules) obtient un accès API IsAuthenticated.
        mock_verify.return_value = {'uid': 'stranger-uid', 'email': 'stranger@example.com'}

        response = self._request_with_token()

        self.assertEqual(response.status_code, 401)
        self.assertFalse(User.objects.filter(email_hash__isnull=False, firebase_uid='stranger-uid').exists())

    @patch('core.authentication.auth.verify_id_token')
    def test_invalid_token_returns_generic_message(self, mock_verify):
        # Sécurité (finding H1) : le message d'exception brut du SDK ne
        # doit jamais atteindre le client.
        mock_verify.side_effect = ValueError('some internal Firebase SDK detail')

        response = self._request_with_token()

        self.assertEqual(response.status_code, 401)
        self.assertNotIn('internal Firebase SDK detail', response.content.decode())

    def test_whitespace_authorization_header_does_not_crash(self):
        # Sécurité (finding H2) : IndexError non catché sur un header
        # Authorization composé uniquement d'espaces.
        response = APIClient().get('/api/v1/auth/me/', HTTP_AUTHORIZATION='   ')
        self.assertEqual(response.status_code, 401)


class MeViewTests(APITestCase):
    """
    Exercises GET/PATCH /api/v1/auth/me/ with `force_authenticate`, i.e.
    bypassing FirebaseAuthentication itself (that part is Firebase's
    contract, not ours) — what we're actually verifying is that once a user
    IS authenticated, the endpoint returns the right shape and enforces the
    right write boundary.
    """

    def setUp(self):
        self.department = Department.objects.create(name='Ingénierie', color='#22d3ee')
        self.user = User.objects.create(
            email='dev@sokensdigital.com',
            first_name='Ada',
            last_name='Lovelace',
            department=self.department,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_get_me_returns_profile_with_department(self):
        response = self.client.get('/api/v1/auth/me/')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['email'], 'dev@sokensdigital.com')
        self.assertEqual(data['first_name'], 'Ada')
        self.assertEqual(data['department']['name'], 'Ingénierie')

    def test_unauthenticated_request_is_rejected(self):
        anon_client = APIClient()
        response = anon_client.get('/api/v1/auth/me/')
        self.assertEqual(response.status_code, 401)

    def test_patch_updates_self_editable_fields_only(self):
        response = self.client.patch(
            '/api/v1/auth/me/',
            {
                'first_name': 'Grace',
                'is_staff': True,  # must be silently ignored, not applied
                'email': 'someone-else@sokensdigital.com',  # must be ignored too
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Grace')
        self.assertFalse(self.user.is_staff)
        self.assertEqual(self.user.email, 'dev@sokensdigital.com')


class ProvisionUserViewTests(APITestCase):
    """Firebase Admin SDK + Firestore are mocked — this environment has no
    real credentials configured. What's under test is the Django-side
    orchestration (permissions, rollback-on-failure, User row creation),
    not Firebase itself."""

    def setUp(self):
        self.department = Department.objects.create(name='Technique', color='#22d3ee')
        # Créer un compte = attribuer des rôles : Super-Admin uniquement.
        self.rh_user = User.objects.create(email='rh@sokensdigital.com', first_name='RH')
        _give_role(self.rh_user, ROLE_SUPER_ADMIN)
        self.admin_staff = User.objects.create(email='admin-staff@sokensdigital.com', first_name='Adm')
        _give_role(self.admin_staff, ROLE_RESPONSABLE_ADMINISTRATIF)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_rh = APIClient()
        self.client_rh.force_authenticate(user=self.rh_user)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def payload(self, **overrides):
        data = {
            'email': 'new.employee@sokensdigital.com',
            'password': 'a-strong-password',
            'first_name': 'New',
            'last_name': 'Employee',
            'roles': ['DEVELOPPEUR'],
            'department_id': str(self.department.id),
        }
        data.update(overrides)
        return data

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_rh_can_provision_user(self, mock_create_user, mock_create_profile):
        mock_create_user.return_value = MagicMock(uid='firebase-uid-123')

        response = self.client_rh.post('/api/v1/users/provision/', self.payload(), format='json')

        self.assertEqual(response.status_code, 201)
        mock_create_user.assert_called_once()
        mock_create_profile.assert_called_once_with('firebase-uid-123', {
            'email': 'new.employee@sokensdigital.com',
            'firstName': 'New',
            'lastName': 'Employee',
            'avatarUrl': None,
            'roles': ['DEVELOPPEUR'],
            'departmentId': str(self.department.id),
        })
        user = User.objects.get(email_hash__isnull=False, firebase_uid='firebase-uid-123')
        self.assertEqual(user.first_name, 'New')
        self.assertEqual(user.department_id, self.department.id)

    @patch('firebase_admin.auth.create_user')
    def test_outsider_forbidden(self, mock_create_user):
        response = self.client_outsider.post('/api/v1/users/provision/', self.payload(), format='json')
        self.assertEqual(response.status_code, 403)
        mock_create_user.assert_not_called()

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.delete_user')
    @patch('firebase_admin.auth.create_user')
    def test_firestore_failure_rolls_back_firebase_user(self, mock_create_user, mock_delete_user, mock_create_profile):
        mock_create_user.return_value = MagicMock(uid='firebase-uid-456')
        mock_create_profile.side_effect = RuntimeError('Firestore unreachable')

        with self.assertRaises(RuntimeError):
            self.client_rh.post('/api/v1/users/provision/', self.payload(), format='json')

        mock_delete_user.assert_called_once_with('firebase-uid-456')
        self.assertFalse(User.objects.filter(firebase_uid='firebase-uid-456').exists())

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_long_avatar_url_is_accepted(self, mock_create_user, mock_create_profile):
        """Les URL de photos envoyées dépassent souvent 200 caractères (ancienne
        limite du champ) : la création plantait en 500 sur Postgres."""
        mock_create_user.return_value = MagicMock(uid='firebase-uid-long')
        avatar = 'https://example.supabase.co/storage/v1/object/public/avatars/' + 'a' * 300 + '.webp'

        response = self.client_rh.post('/api/v1/users/provision/', self.payload(avatar_url=avatar), format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(User.objects.get(firebase_uid='firebase-uid-long').avatar_url, avatar)

    def _email_exists(self):
        from firebase_admin import auth as firebase_auth
        return firebase_auth.EmailAlreadyExistsError('EMAIL_EXISTS', None, None)

    @patch('firebase_admin.auth.create_user')
    def test_existing_account_without_employee_profile_is_recoverable(self, mock_create_user):
        """Essai précédent interrompu après la création du compte : on renvoie
        l'utilisateur pour que le formulaire crée sa fiche employé."""
        mock_create_user.side_effect = self._email_exists()
        user = User.objects.create(email='new.employee@sokensdigital.com', first_name='New', firebase_uid='uid-1')

        response = self.client_rh.post('/api/v1/users/provision/', self.payload(), format='json')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['user_id'], str(user.pk))

    @patch('firebase_admin.auth.create_user')
    def test_existing_employee_email_is_named(self, mock_create_user):
        from hr.models import EmployeeProfile

        mock_create_user.side_effect = self._email_exists()
        user = User.objects.create(email='new.employee@sokensdigital.com', first_name='Ada', last_name='L', firebase_uid='uid-2')
        EmployeeProfile.objects.create(user=user, position='Dev')

        response = self.client_rh.post('/api/v1/users/provision/', self.payload(), format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('Ada L', response.data['detail'])
        self.assertNotIn('user_id', response.data)

    @patch('firebase_admin.auth.create_user')
    def test_firebase_only_account_points_to_the_console(self, mock_create_user):
        mock_create_user.side_effect = self._email_exists()

        response = self.client_rh.post('/api/v1/users/provision/', self.payload(), format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('console', response.data['detail'])

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_responsable_administratif_can_provision_but_not_delete(self, mock_create_user, mock_create_profile):
        mock_create_user.return_value = MagicMock(uid='firebase-uid-ra')
        client = self._admin_staff_client()
        self.assertEqual(client.post('/api/v1/users/provision/', self.payload(), format='json').status_code, 201)
        created = User.objects.get(firebase_uid='firebase-uid-ra')
        self.assertEqual(client.delete(f'/api/v1/users/{created.pk}/account/').status_code in (403, 405), True)
        self.assertTrue(User.objects.filter(pk=created.pk, is_active=True).exists())

    @patch('firebase_admin.auth.create_user')
    def test_rh_cannot_provision_super_admin(self, mock_create_user):
        response = self._admin_staff_client().post('/api/v1/users/provision/', self.payload(roles=['SUPER_ADMIN']), format='json')
        self.assertEqual(response.status_code, 403)
        mock_create_user.assert_not_called()

    @patch('firebase_admin.auth.create_user')
    def test_rh_cannot_provision_super_admin_cumulated_with_another_role(self, mock_create_user):
        # Le garde-fou porte sur la liste entiere, pas seulement un role
        # isole en premiere position : cumuler SUPER_ADMIN avec autre chose
        # reste l'attribution de SUPER_ADMIN.
        response = self._admin_staff_client().post(
            '/api/v1/users/provision/', self.payload(roles=['COMPTABLE', 'SUPER_ADMIN']), format='json',
        )
        self.assertEqual(response.status_code, 403)
        mock_create_user.assert_not_called()

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_super_admin_can_provision_super_admin(self, mock_create_user, mock_create_profile):
        mock_create_user.return_value = MagicMock(uid='firebase-uid-789')
        super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(super_admin, ROLE_SUPER_ADMIN)
        client = APIClient()
        client.force_authenticate(user=super_admin)

        response = client.post('/api/v1/users/provision/', self.payload(roles=['SUPER_ADMIN']), format='json')
        self.assertEqual(response.status_code, 201)

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_provisioning_grants_the_matching_django_role(self, mock_create_user, mock_create_profile):
        """Regression test: has_role() checks user.roles (Django), not the
        Firestore profile — a provisioned account with no Django role gets
        403'd on every permission-gated endpoint despite Firestore saying
        it has one. See core.serializers.APP_ROLE_TO_DJANGO_ROLE."""
        mock_create_user.return_value = MagicMock(uid='firebase-uid-role-sync')

        response = self.client_rh.post(
            '/api/v1/users/provision/', self.payload(roles=['CHEF_DE_PROJET']), format='json',
        )

        self.assertEqual(response.status_code, 201)
        user = User.objects.get(firebase_uid='firebase-uid-role-sync')
        self.assertEqual(list(user.roles.values_list('name', flat=True)), [ROLE_PROJECT_MANAGER])

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_provisioning_grants_all_cumulated_django_roles(self, mock_create_user, mock_create_profile):
        # Decision du 10/09/2026 : un employe peut cumuler plusieurs roles
        # applicatifs des sa creation (ex: Comptable + Caissier).
        mock_create_user.return_value = MagicMock(uid='firebase-uid-cumul')

        response = self.client_rh.post(
            '/api/v1/users/provision/', self.payload(roles=['COMPTABLE', 'CAISSIER']), format='json',
        )

        self.assertEqual(response.status_code, 201)
        user = User.objects.get(firebase_uid='firebase-uid-cumul')
        self.assertEqual(
            set(user.roles.values_list('name', flat=True)), {ROLE_COMPTABLE, ROLE_CAISSIER},
        )

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_provisioning_with_unknown_role_is_refused(self, mock_create_user, mock_create_profile):
        # Référentiel 2026 : un rôle hors référentiel (ex. ancien « AUTRE ») est refusé.
        response = self.client_rh.post('/api/v1/users/provision/', self.payload(roles=['AUTRE']), format='json')
        self.assertEqual(response.status_code, 400)
        mock_create_user.assert_not_called()

    @patch('core.views.create_profile')
    @patch('firebase_admin.auth.create_user')
    def test_functional_role_cap(self, mock_create_user, mock_create_profile):
        mock_create_user.return_value = MagicMock(uid='firebase-uid-cap')
        three = self.payload(roles=['COMPTABLE', 'CAISSIER', 'COMMERCIAL'])
        self.assertEqual(self.client_rh.post('/api/v1/users/provision/', three, format='json').status_code, 400)
        # Super-Admin + 2 rôles fonctionnels : accepté.
        ok = self.payload(roles=['SUPER_ADMIN', 'RESPONSABLE_OPERATIONS', 'CHEF_DE_PROJET'])
        self.assertEqual(self.client_rh.post('/api/v1/users/provision/', ok, format='json').status_code, 201)

    def _admin_staff_client(self):
        client = APIClient()
        client.force_authenticate(user=self.admin_staff)
        return client


class SetUserRoleViewTests(APITestCase):
    def setUp(self):
        self.department = Department.objects.create(name='Finance', color='#22d3ee')
        self.super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)

        self.rh_user = User.objects.create(email='rh@sokensdigital.com', first_name='RH')
        _give_role(self.rh_user, ROLE_RESPONSABLE_ADMINISTRATIF)

        self.employee = User.objects.create(
            email='employee@sokensdigital.com', first_name='Employee', firebase_uid='firebase-uid-existing',
        )

        self.client_super_admin = APIClient()
        self.client_super_admin.force_authenticate(user=self.super_admin)

        self.client_rh = APIClient()
        self.client_rh.force_authenticate(user=self.rh_user)

    @patch('core.views.update_profile_fields')
    def test_super_admin_can_change_role(self, mock_update):
        response = self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/',
            {'roles': ['COMPTABLE'], 'department_id': str(self.department.id)},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        mock_update.assert_called_once_with('firebase-uid-existing', {
            'roles': ['COMPTABLE'],
            'departmentId': str(self.department.id),
        })
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.department_id, self.department.id)
        self.assertEqual(list(self.employee.roles.values_list('name', flat=True)), [ROLE_COMPTABLE])

    @patch('core.views.update_profile_fields')
    def test_super_admin_can_cumulate_roles(self, mock_update):
        # Decision du 10/09/2026 : le cumul de roles doit etre effectif des
        # la creation ET modifiable ensuite via ce meme endpoint.
        response = self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['COMPTABLE', 'CAISSIER']}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.employee.refresh_from_db()
        self.assertEqual(
            set(self.employee.roles.values_list('name', flat=True)), {ROLE_COMPTABLE, ROLE_CAISSIER},
        )

    @patch('core.views.update_profile_fields')
    def test_changing_role_replaces_the_previous_django_role(self, mock_update):
        _give_role(self.employee, ROLE_DEVELOPER)
        self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['COMPTABLE']}, format='json',
        )
        self.employee.refresh_from_db()
        self.assertEqual(list(self.employee.roles.values_list('name', flat=True)), [ROLE_COMPTABLE])

    @patch('core.views.update_profile_fields')
    def test_rh_cannot_change_role(self, mock_update):
        response = self.client_rh.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['COMPTABLE']}, format='json',
        )
        self.assertEqual(response.status_code, 403)
        mock_update.assert_not_called()

    def test_user_without_firebase_account_rejected(self):
        no_firebase_user = User.objects.create(email='no-firebase@sokensdigital.com', first_name='NoFirebase')
        response = self.client_super_admin.patch(
            f'/api/v1/users/{no_firebase_user.id}/role/', {'roles': ['COMPTABLE']}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    @patch('core.views.notify_roles')
    @patch('core.views.update_profile_fields')
    def test_granting_super_admin_emails_other_super_admins(self, mock_update, mock_notify_roles):
        # Decision du 10/09/2026 : attribuer/retirer SUPER_ADMIN est une
        # action tres critique -> e-mail en plus du push.
        _give_role(self.employee, ROLE_DEVELOPER)
        self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['SUPER_ADMIN']}, format='json',
        )
        mock_notify_roles.assert_called_once()
        args, kwargs = mock_notify_roles.call_args
        self.assertEqual(args[0], (ROLE_SUPER_ADMIN,))
        self.assertTrue(kwargs.get('email'))

    @patch('core.views.notify_roles')
    @patch('core.views.update_profile_fields')
    def test_non_super_admin_role_change_does_not_email(self, mock_update, mock_notify_roles):
        self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['COMPTABLE']}, format='json',
        )
        mock_notify_roles.assert_not_called()

    @patch('core.views.notify_roles')
    @patch('core.views.update_profile_fields')
    def test_super_admin_cannot_change_another_super_admin_roles(self, mock_update, mock_notify_roles):
        _give_role(self.employee, ROLE_SUPER_ADMIN)
        response = self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/role/', {'roles': ['COMPTABLE']}, format='json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(has_role(self.employee, ROLE_SUPER_ADMIN))
        mock_update.assert_not_called()
        res = self.client_super_admin.patch(
            f'/api/v1/users/{self.employee.id}/permissions/', {'permissions': {}}, format='json',
        )
        self.assertEqual(res.status_code, 403)


class ChatRoomsEnsureViewTests(APITestCase):
    @patch('core.views.invalidate_role_cache')
    @patch('core.views.update_profile_fields')
    @patch('core.firestore_client.get_profile_department', return_value=None)
    @patch('core.views.upsert_chat_room')
    @patch('core.firestore_client.get_chat_room', return_value=None)
    def test_creates_missing_department_room_and_syncs_profile(self, _get, upsert, _pdep, update_profile, _inv):
        dept = Department.objects.create(name='Marketing', color='#000')
        user = User.objects.create(email='m@sokensdigital.com', firebase_uid='uid-m', department=dept)
        self.client.force_authenticate(user=user)
        res = self.client.post('/api/v1/chat/rooms/ensure/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['department_id'], str(dept.id))
        room_ids = [c.args[0] for c in upsert.call_args_list]
        self.assertIn(f'dept-{dept.id}', room_ids)
        update_profile.assert_called_once_with('uid-m', {'departmentId': str(dept.id)})


class ChatRoomReadViewTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(email='reader@sokensdigital.com', firebase_uid='uid-reader')
        self.client.force_authenticate(user=self.user)

    @patch('core.firestore_client.sync_chat_room_activity')
    @patch('core.views._can_access_room', return_value=True)
    def test_member_marks_room_read(self, _access, sync):
        res = self.client.post('/api/v1/chat/rooms/room123/read/')
        self.assertEqual(res.status_code, 204)
        sync.assert_called_once_with('room123', 'uid-reader')

    @patch('core.notifications.notify')
    @patch('core.firestore_client.claim_message_notification', return_value=True)
    @patch('core.firestore_client.get_chat_room', return_value={'roomType': 'DIRECT', 'memberUids': ['uid-reader', 'uid-other'], 'name': ''})
    @patch('core.firestore_client.sync_chat_room_activity')
    @patch('core.views._can_access_room', return_value=True)
    def test_sent_message_notifies_other_members_once(self, _access, sync, _room, claim, notify_mock):
        other = User.objects.create(email='other@sokensdigital.com', firebase_uid='uid-other')
        User.objects.create(email='stranger@sokensdigital.com', firebase_uid='uid-stranger')
        sync.return_value = {'id': 'm1', 'authorUid': 'uid-reader', 'authorName': 'Moi', 'text': 'Bonjour'}
        self.assertEqual(self.client.post('/api/v1/chat/rooms/room123/read/', {'sent': True}, format='json').status_code, 204)
        notify_mock.assert_called_once()
        self.assertEqual(notify_mock.call_args.args[0], other)
        self.assertEqual(notify_mock.call_args.kwargs['message'], 'Bonjour')
        # Simple lecture : aucune notification.
        notify_mock.reset_mock()
        self.client.post('/api/v1/chat/rooms/room123/read/')
        notify_mock.assert_not_called()

    @patch('core.notifications.notify')
    @patch('core.firestore_client.sync_chat_room_activity')
    @patch('core.views._can_access_room', return_value=True)
    def test_cannot_notify_for_someone_elses_message(self, _access, sync, notify_mock):
        sync.return_value = {'id': 'm2', 'authorUid': 'uid-other', 'text': 'x'}
        self.client.post('/api/v1/chat/rooms/room123/read/', {'sent': True}, format='json')
        notify_mock.assert_not_called()

    @patch('core.firestore_client.sync_chat_room_activity')
    @patch('core.views._can_access_room', return_value=False)
    def test_non_member_refused(self, _access, sync):
        self.assertEqual(self.client.post('/api/v1/chat/rooms/room123/read/').status_code, 403)
        sync.assert_not_called()


class DeactivateUserViewTests(APITestCase):
    def setUp(self):
        self.super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)
        self.other_super_admin = User.objects.create(email='super2@sokensdigital.com', first_name='Super2')
        _give_role(self.other_super_admin, ROLE_SUPER_ADMIN)
        self.employee = User.objects.create(
            email='employee@sokensdigital.com', first_name='Employee', firebase_uid='firebase-uid-existing',
        )
        self.rh_user = User.objects.create(email='rh@sokensdigital.com', first_name='RH')
        _give_role(self.rh_user, ROLE_RESPONSABLE_ADMINISTRATIF)

        self.client_super_admin = APIClient()
        self.client_super_admin.force_authenticate(user=self.super_admin)
        self.client_rh = APIClient()
        self.client_rh.force_authenticate(user=self.rh_user)

    @patch('core.views.notify_roles')
    @patch('firebase_admin.auth.update_user')
    def test_super_admin_can_deactivate_a_user(self, mock_update_user, mock_notify_roles):
        response = self.client_super_admin.post(f'/api/v1/users/{self.employee.id}/deactivate/')
        self.assertEqual(response.status_code, 200)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_active)
        mock_update_user.assert_called_once_with('firebase-uid-existing', disabled=True)

        # Suppression d'un utilisateur = action tres critique -> e-mail.
        mock_notify_roles.assert_called_once()
        args, kwargs = mock_notify_roles.call_args
        self.assertEqual(args[0], (ROLE_SUPER_ADMIN,))
        self.assertTrue(kwargs.get('email'))

    def test_rh_cannot_deactivate(self):
        response = self.client_rh.post(f'/api/v1/users/{self.employee.id}/deactivate/')
        self.assertEqual(response.status_code, 403)
        self.employee.refresh_from_db()
        self.assertTrue(self.employee.is_active)

    def test_cannot_deactivate_own_account(self):
        response = self.client_super_admin.post(f'/api/v1/users/{self.super_admin.id}/deactivate/')
        self.assertEqual(response.status_code, 400)

    def test_unknown_user_404s(self):
        import uuid
        response = self.client_super_admin.post(f'/api/v1/users/{uuid.uuid4()}/deactivate/')
        self.assertEqual(response.status_code, 404)


class DepartmentViewSetTests(APITestCase):
    def setUp(self):
        self.super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)

        self.client_super_admin = APIClient()
        self.client_super_admin.force_authenticate(user=self.super_admin)

    @patch('core.views.upsert_chat_room')
    def test_create_pushes_firestore_chat_room(self, mock_upsert):
        response = self.client_super_admin.post('/api/v1/departments/', {'name': 'Technique'}, format='json')
        self.assertEqual(response.status_code, 201)
        department_id = response.json()['id']
        mock_upsert.assert_called_once_with(f'dept-{department_id}', {
            'name': 'Salon Technique',
            'roomType': 'DEPARTMENT',
            'departmentId': department_id,
        })

    def test_list_includes_member_count_and_preview(self):
        department = Department.objects.create(name='Technique', color='#22d3ee')
        member_a = User.objects.create(email='a@sokensdigital.com', first_name='Ada', last_name='A')
        member_a.department = department
        member_a.save(update_fields=['department'])
        member_b = User.objects.create(email='b@sokensdigital.com', first_name='Bob', last_name='B')
        member_b.department = department
        member_b.save(update_fields=['department'])

        response = self.client_super_admin.get('/api/v1/departments/')
        self.assertEqual(response.status_code, 200)
        row = next(r for r in response.json()['results'] if r['id'] == str(department.id))
        self.assertEqual(row['member_count'], 2)
        self.assertEqual(len(row['members']), 2)

    def test_cannot_delete_department_with_members(self):
        department = Department.objects.create(name='Technique', color='#22d3ee')
        member = User.objects.create(email='member@sokensdigital.com', first_name='Ada', department=department)

        response = self.client_super_admin.delete(f'/api/v1/departments/{department.id}/')

        self.assertEqual(response.status_code, 400)
        self.assertTrue(Department.objects.filter(id=department.id).exists())
        member.refresh_from_db()
        self.assertEqual(member.department_id, department.id)

    def test_can_delete_department_without_members(self):
        department = Department.objects.create(name='Technique', color='#22d3ee')

        response = self.client_super_admin.delete(f'/api/v1/departments/{department.id}/')

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Department.objects.filter(id=department.id).exists())


class AuditLogViewSetTests(APITestCase):
    def setUp(self):
        self.super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        Department.objects.create(name='À supprimer').delete(user=self.super_admin)

        self.client_super_admin = APIClient()
        self.client_super_admin.force_authenticate(user=self.super_admin)

        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_super_admin_can_list_audit_logs(self):
        response = self.client_super_admin.get('/api/v1/audit-logs/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['count'], AuditLog.objects.count())
        self.assertGreaterEqual(AuditLog.objects.count(), 1)

    def test_outsider_forbidden(self):
        response = self.client_outsider.get('/api/v1/audit-logs/')
        self.assertEqual(response.status_code, 403)

    def test_write_requests_are_logged_with_department_and_filterable(self):
        compta = Department.objects.create(name='Comptabilité et fiscalité')
        self.super_admin.department = compta
        self.super_admin.save()
        response = self.client_super_admin.post('/api/v1/departments/', {'name': 'Nouveau pôle'}, format='json')
        self.assertIn(response.status_code, (200, 201))
        log = AuditLog.objects.filter(details__auto=True, action='CREATION').latest('created_at')
        self.assertEqual(log.user, self.super_admin)
        self.assertEqual(log.department, compta)
        self.assertEqual(log.details['label'], 'Nouveau pôle')

        response = self.client_super_admin.get(f'/api/v1/audit-logs/?department={compta.id}')
        self.assertEqual(response.status_code, 200)
        results = response.json()['results']
        self.assertTrue(results)
        self.assertTrue(all(r['department_name'] == 'Comptabilité et fiscalité' for r in results))
        self.assertIn('user_roles', results[0])

    def test_reads_are_not_logged(self):
        before = AuditLog.objects.count()
        self.client_super_admin.get('/api/v1/audit-logs/')
        self.assertEqual(AuditLog.objects.count(), before)

    def test_api_delete_is_logged_once_with_author(self):
        dept = Department.objects.create(name='Temporaire')
        before = AuditLog.objects.count()
        response = self.client_super_admin.delete(f'/api/v1/departments/{dept.id}/')
        self.assertIn(response.status_code, (200, 204))
        new_logs = AuditLog.objects.filter(entity_id=str(dept.id))
        self.assertEqual(AuditLog.objects.count(), before + new_logs.count())
        self.assertEqual(new_logs.count(), 1)
        self.assertEqual(new_logs.get().user, self.super_admin)


class UserListViewTests(APITestCase):
    def setUp(self):
        User.objects.create(email='someone@sokensdigital.com', first_name='Someone')

        self.marketing_user = User.objects.create(email='marketing@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.outsider = User.objects.create(email='dev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

    def test_marketing_can_list_users(self):
        client = APIClient()
        client.force_authenticate(user=self.marketing_user)
        response = client.get('/api/v1/users/')
        self.assertEqual(response.status_code, 200)

    def test_super_admin_can_list_users(self):
        super_admin = User.objects.create(email='super@sokensdigital.com', first_name='Super')
        _give_role(super_admin, ROLE_SUPER_ADMIN)
        client = APIClient()
        client.force_authenticate(user=super_admin)
        response = client.get('/api/v1/users/')
        self.assertEqual(response.status_code, 200)

    def test_outsider_forbidden(self):
        client = APIClient()
        client.force_authenticate(user=self.outsider)
        response = client.get('/api/v1/users/')
        self.assertEqual(response.status_code, 403)


class GlobalSearchTests(APITestCase):
    def setUp(self):
        from marketing.models import Lead
        from projects.models import Project

        self.marketing_user = User.objects.create(email='searchmkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)

        self.commercial_a = User.objects.create(email='searchcom-a@sokensdigital.com', first_name='CommercialA')
        _give_role(self.commercial_a, ROLE_COMMERCIAL)

        self.commercial_b = User.objects.create(email='searchcom-b@sokensdigital.com', first_name='CommercialB')
        _give_role(self.commercial_b, ROLE_COMMERCIAL)

        self.outsider = User.objects.create(email='searchdev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.lead_a = Lead.objects.create(
            first_name='Zelda', last_name='Fitzgerald', email='zelda@example.com',
            source='SITE_WEB', assigned_to=self.commercial_a,
        )
        self.lead_b = Lead.objects.create(
            first_name='Zelig', last_name='Smith', email='zelig@example.com',
            source='SITE_WEB', assigned_to=self.commercial_b,
        )
        Project.objects.create(name='Zenith Cloud Migration', lead_project_manager=self.marketing_user)

        self.client_marketing = APIClient()
        self.client_marketing.force_authenticate(user=self.marketing_user)
        self.client_commercial_a = APIClient()
        self.client_commercial_a.force_authenticate(user=self.commercial_a)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_short_query_returns_empty(self):
        response = self.client_marketing.get('/api/v1/search/?q=z')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])

    def test_marketing_finds_both_leads(self):
        response = self.client_marketing.get('/api/v1/search/?q=Zel')
        labels = [r['label'] for r in response.json() if r['category'] == 'Leads']
        self.assertIn('Zelda Fitzgerald', labels)
        self.assertIn('Zelig Smith', labels)

    def test_commercial_only_finds_own_lead(self):
        response = self.client_commercial_a.get('/api/v1/search/?q=Zel')
        labels = [r['label'] for r in response.json() if r['category'] == 'Leads']
        self.assertIn('Zelda Fitzgerald', labels)
        self.assertNotIn('Zelig Smith', labels)

    def test_outsider_sees_no_lead_results_but_no_error(self):
        response = self.client_outsider.get('/api/v1/search/?q=Zel')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r for r in response.json() if r['category'] == 'Leads'], [])

    def test_project_search_visible_to_lead(self):
        response = self.client_marketing.get('/api/v1/search/?q=Zenith')
        labels = [r['label'] for r in response.json() if r['category'] == 'Projets']
        self.assertIn('Zenith Cloud Migration', labels)

    def test_project_search_not_visible_to_non_member(self):
        response = self.client_commercial_a.get('/api/v1/search/?q=Zenith')
        labels = [r['label'] for r in response.json() if r['category'] == 'Projets']
        self.assertNotIn('Zenith Cloud Migration', labels)


class GlobalDashboardTests(APITestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.marketing_user = User.objects.create(email='dashmkt@sokensdigital.com', first_name='Marketing')
        _give_role(self.marketing_user, ROLE_RESPONSABLE_MARKETING_COM)
        self.outsider = User.objects.create(email='dashdev@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

    def test_authenticated_user_sees_dashboard(self):
        client = APIClient()
        client.force_authenticate(user=self.marketing_user)
        response = client.get('/api/v1/dashboard/')
        self.assertEqual(response.status_code, 200)
        for key in [
            'active_employees', 'new_hires_this_month', 'weighted_pipeline', 'total_leads',
            'social_posts_published_this_month', 'cash_balance', 'gross_result',
            'active_projects', 'pending_disbursements', 'open_tickets',
        ]:
            self.assertIn(key, response.json())

    def test_developer_sees_activity_without_amounts(self):
        # Même tableau pour tous, sauf les développeurs : montants retirés.
        client_marketing = APIClient()
        client_marketing.force_authenticate(user=self.marketing_user)
        client_outsider = APIClient()
        client_outsider.force_authenticate(user=self.outsider)
        full = client_marketing.get('/api/v1/dashboard/').json()
        dev = client_outsider.get('/api/v1/dashboard/').json()
        self.assertTrue(dev['finance_hidden'])
        self.assertIsNone(dev['cash_balance'])
        self.assertNotIn('finance_hidden', full)
        self.assertEqual(full['active_projects'], dev['active_projects'])

    def test_user_without_role_gets_no_amounts(self):
        nobody = User.objects.create(email='sansrole@sokensdigital.com', first_name='Sans')
        client = APIClient()
        client.force_authenticate(user=nobody)
        data = client.get('/api/v1/dashboard/').json()
        self.assertTrue(data['finance_hidden'])
        self.assertIsNone(data['gross_result'])

    def test_unauthenticated_is_rejected(self):
        response = APIClient().get('/api/v1/dashboard/')
        self.assertIn(response.status_code, (401, 403))

    def test_figures_come_from_real_records(self):
        from datetime import date
        from marketing.models import Lead
        from projects.models import Project

        Lead.objects.create(first_name='A', last_name='B', email='a@b.ga', source=Lead.Source.SITE_WEB)
        Project.objects.create(name='Site vitrine', category='Développement Web', budget='1000000')
        Project.objects.create(
            name='Appli', category='Mobile', status=Project.Status.TERMINE,
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 21),
        )
        client = APIClient()
        client.force_authenticate(user=self.marketing_user)
        data = client.get('/api/v1/dashboard/').json()

        self.assertEqual(data['leads_this_month'], 1)
        self.assertEqual(data['trends']['leads'][-1], 1)
        self.assertEqual(len(data['trends']['months']), 12)
        self.assertEqual(data['avg_delivery_days'], 20)
        self.assertEqual(data['delivery_rate'], 100)
        self.assertEqual(
            {c['name']: c['count'] for c in data['project_categories']},
            {'Développement Web': 1, 'Mobile': 1},
        )
        # 1 lead + 2 projets créés aujourd'hui.
        self.assertEqual(sum(day['current'] for day in data['activity_weekly']), 3)
        self.assertEqual(len(data['activity_monthly']), 12)
        self.assertEqual(data['quotes'], {'signed': 0, 'pending': 0, 'refused': 0})


class GetProfileRolesCacheTests(APITestCase):
    """get_profile_roles() used to hit Firestore on every call (i.e. every
    authenticated request) — this is the fix: cache the result briefly so
    repeated calls for the same uid don't each pay a Firestore round-trip."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def _mock_snapshot(self, exists, roles=None, legacy_role=None):
        snapshot = MagicMock()
        snapshot.exists = exists
        if not exists:
            snapshot.to_dict.return_value = None
        elif roles is not None:
            snapshot.to_dict.return_value = {'roles': roles}
        else:
            snapshot.to_dict.return_value = {'role': legacy_role}
        return snapshot

    def test_second_call_uses_cache_not_firestore(self):
        from core.firestore_client import get_profile_roles

        with patch('core.firestore_client._get_client') as mock_get_client:
            mock_get_client.return_value.collection.return_value.document.return_value.get.return_value = (
                self._mock_snapshot(exists=True, roles=['COMMERCIAL'])
            )
            first = get_profile_roles('uid-1')
            second = get_profile_roles('uid-1')

        self.assertEqual(first, ['COMMERCIAL'])
        self.assertEqual(second, ['COMMERCIAL'])
        mock_get_client.return_value.collection.return_value.document.return_value.get.assert_called_once()

    def test_no_role_is_cached_too_not_just_a_miss(self):
        from core.firestore_client import get_profile_roles

        with patch('core.firestore_client._get_client') as mock_get_client:
            mock_get_client.return_value.collection.return_value.document.return_value.get.return_value = (
                self._mock_snapshot(exists=False)
            )
            first = get_profile_roles('uid-2')
            second = get_profile_roles('uid-2')

        self.assertEqual(first, [])
        self.assertEqual(second, [])
        mock_get_client.return_value.collection.return_value.document.return_value.get.assert_called_once()

    def test_invalidate_forces_a_fresh_fetch(self):
        from core.firestore_client import get_profile_roles, invalidate_role_cache

        with patch('core.firestore_client._get_client') as mock_get_client:
            mock_get_client.return_value.collection.return_value.document.return_value.get.side_effect = [
                self._mock_snapshot(exists=True, roles=['COMMERCIAL']),
                self._mock_snapshot(exists=True, roles=['RESPONSABLE_MARKETING']),
            ]
            first = get_profile_roles('uid-3')
            invalidate_role_cache('uid-3')
            second = get_profile_roles('uid-3')

        self.assertEqual(first, ['COMMERCIAL'])
        self.assertEqual(second, ['RESPONSABLE_MARKETING'])

    def test_cache_backend_error_falls_back_to_firestore(self):
        from core.firestore_client import get_profile_roles

        with patch('core.firestore_client.cache.get', side_effect=ConnectionError('cache down')), \
             patch('core.firestore_client.cache.set', side_effect=ConnectionError('cache down')), \
             patch('core.firestore_client._get_client') as mock_get_client:
            mock_get_client.return_value.collection.return_value.document.return_value.get.return_value = (
                self._mock_snapshot(exists=True, roles=['COMMERCIAL'])
            )
            roles = get_profile_roles('uid-4')

        self.assertEqual(roles, ['COMMERCIAL'])

    def test_legacy_singular_role_field_is_read_as_a_one_item_list(self):
        # Profil ecrit avant la bascule cumul-de-roles (decision du
        # 10/09/2026) : encore `role` (string), pas `roles` (array). Doit
        # continuer a fonctionner tel quel jusqu'a la prochaine edition via
        # SetUserRoleView (qui ecrit toujours `roles`).
        from core.firestore_client import get_profile_roles

        with patch('core.firestore_client._get_client') as mock_get_client:
            mock_get_client.return_value.collection.return_value.document.return_value.get.return_value = (
                self._mock_snapshot(exists=True, legacy_role='COMMERCIAL')
            )
            roles = get_profile_roles('uid-5')

        self.assertEqual(roles, ['COMMERCIAL'])


class AvatarUploadViewTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(email='avatar@sokensdigital.com', first_name='Ada')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        # Court-circuite la création du bucket `pieces_jointes` : ce n'est
        # pas ce que ces tests vérifient, et sans ça le nombre d'appels
        # `_session.post` dépendrait de l'ordre d'exécution des tests
        # (premier upload du process = 1 appel de plus que les suivants).
        from core import storage
        storage._private_buckets_ensured.add(storage.ATTACHMENTS_BUCKET_NAME)
        self.addCleanup(storage._private_buckets_ensured.discard, storage.ATTACHMENTS_BUCKET_NAME)

    def image_file(self, size=None):
        if size is not None:
            content = b'\x00' * size
        else:
            buffer = io.BytesIO()
            Image.new('RGB', (10, 10), color='blue').save(buffer, format='PNG')
            content = buffer.getvalue()
        return SimpleUploadedFile('avatar.png', content, content_type='image/png')

    def test_unauthenticated_request_is_rejected(self):
        response = APIClient().post('/api/v1/uploads/avatar/', {'file': self.image_file()}, format='multipart')
        self.assertEqual(response.status_code, 401)

    def test_no_file_rejected(self):
        response = self.client.post('/api/v1/uploads/avatar/', {}, format='multipart')
        self.assertEqual(response.status_code, 400)

    def test_oversized_file_rejected(self):
        # Plafond du bucket privé `pieces_jointes` : 15 Mo (voir
        # docs/ROADMAP_TECHNIQUE.md).
        response = self.client.post(
            '/api/v1/uploads/avatar/', {'file': self.image_file(size=16 * 1024 * 1024)}, format='multipart',
        )
        self.assertEqual(response.status_code, 400)

    @patch.dict('os.environ', {
        'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key',
    })
    @patch('core.storage._session.post')
    def test_authenticated_user_can_upload_avatar(self, mock_post):
        # Avatars vont dans le bucket privé `pieces_jointes` (décision du
        # 10/09/2026, voir docs/ROADMAP_TECHNIQUE.md) : deux réponses —
        # upload de l'objet, signature de l'URL longue durée (bucket déjà
        # "ensured" via setUp).
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, json=lambda: {'signedURL': '/object/sign/pieces_jointes/avatars/x.jpg?token=abc'}),
        ]
        response = self.client.post('/api/v1/uploads/avatar/', {'file': self.image_file()}, format='multipart')
        self.assertEqual(response.status_code, 201)
        url = response.json()['url']
        self.assertTrue(url.startswith('https://test-project.supabase.co/storage/v1/object/sign/pieces_jointes/avatars/'))


class ChatAttachmentUploadViewTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(email='attach@sokensdigital.com', first_name='Ada')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        # Même court-circuit que AvatarUploadViewTests : bucket privé partagé
        # `pieces_jointes`, création déjà couverte ailleurs.
        from core import storage
        storage._private_buckets_ensured.add(storage.ATTACHMENTS_BUCKET_NAME)
        self.addCleanup(storage._private_buckets_ensured.discard, storage.ATTACHMENTS_BUCKET_NAME)

    def any_file(self, size=100, content_type='application/pdf', name='doc.pdf'):
        return SimpleUploadedFile(name, b'\x00' * size, content_type=content_type)

    def test_unauthenticated_request_is_rejected(self):
        response = APIClient().post('/api/v1/uploads/chat-attachment/', {'file': self.any_file()}, format='multipart')
        self.assertEqual(response.status_code, 401)

    def test_no_file_rejected(self):
        response = self.client.post('/api/v1/uploads/chat-attachment/', {}, format='multipart')
        self.assertEqual(response.status_code, 400)

    def test_oversized_file_rejected(self):
        # Plafond du bucket privé `pieces_jointes` : 15 Mo.
        response = self.client.post(
            '/api/v1/uploads/chat-attachment/', {'file': self.any_file(size=16 * 1024 * 1024)}, format='multipart',
        )
        self.assertEqual(response.status_code, 400)

    @patch.dict('os.environ', {
        'SUPABASE_URL': 'https://test-project.supabase.co', 'SUPABASE_SERVICE_ROLE_KEY': 'test-key',
    })
    @patch('core.storage._session.post')
    def test_authenticated_user_can_upload_allowed_file_type(self, mock_post):
        # Pièces jointes chat dans le bucket privé `pieces_jointes` (décision
        # du 10/09/2026, Cloudinary prévu V2 — voir docs/ROADMAP_TECHNIQUE.md) :
        # deux réponses — upload de l'objet, signature de l'URL longue durée
        # (bucket déjà "ensured" via setUp).
        mock_post.side_effect = [
            Mock(status_code=200, text='{}'),
            Mock(status_code=200, json=lambda: {'signedURL': '/object/sign/pieces_jointes/chat/x.pdf?token=abc'}),
        ]
        response = self.client.post('/api/v1/uploads/chat-attachment/', {'file': self.any_file()}, format='multipart')
        self.assertEqual(response.status_code, 201)
        url = response.json()['url']
        self.assertTrue(url.startswith('https://test-project.supabase.co/storage/v1/object/sign/pieces_jointes/'))

    def test_disallowed_file_type_rejected(self):
        # Défense contre la distribution de malware via un lien de confiance
        # en pièce jointe chat — core.storage.ADMIN_ATTACHMENT_MIME_BY_
        # EXTENSION exclut délibérément les exécutables/scripts.
        response = self.client.post(
            '/api/v1/uploads/chat-attachment/',
            {'file': self.any_file(content_type='application/x-msdownload', name='payload.exe')},
            format='multipart',
        )
        self.assertEqual(response.status_code, 400)


class RoleViewSetTests(APITestCase):
    def setUp(self):
        self.super_admin = User.objects.create(email='super-role@sokensdigital.com', first_name='Super')
        _give_role(self.super_admin, ROLE_SUPER_ADMIN)
        self.outsider = User.objects.create(email='dev-role@sokensdigital.com', first_name='Dev')
        _give_role(self.outsider, ROLE_DEVELOPER)

        self.client_super_admin = APIClient()
        self.client_super_admin.force_authenticate(user=self.super_admin)
        self.client_outsider = APIClient()
        self.client_outsider.force_authenticate(user=self.outsider)

    def test_super_admin_can_list_roles(self):
        response = self.client_super_admin.get('/api/v1/roles/')
        self.assertEqual(response.status_code, 200)
        names = [r['name'] for r in response.json()['results']]
        self.assertIn('Développeur', names)

    def test_any_authenticated_user_can_list_roles(self):
        # The frontend nav needs to read every user's own role's
        # permissions to decide what to show them — not just Super-Admin's.
        response = self.client_outsider.get('/api/v1/roles/')
        self.assertEqual(response.status_code, 200)

    def test_unauthenticated_forbidden(self):
        response = APIClient().get('/api/v1/roles/')
        self.assertEqual(response.status_code, 401)

    def test_outsider_cannot_update_permissions(self):
        role = Role.objects.get(name='Développeur')
        response = self.client_outsider.patch(
            f'/api/v1/roles/{role.id}/', {'permissions': {'projets': ['voir']}}, format='json',
        )
        self.assertEqual(response.status_code, 403)

    def test_super_admin_can_update_permissions(self):
        role = Role.objects.get(name='Développeur')
        response = self.client_super_admin.patch(
            f'/api/v1/roles/{role.id}/', {'permissions': {'projets': ['voir']}}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        role.refresh_from_db()
        self.assertEqual(role.permissions, {'projets': ['voir']})

    def test_invalid_permissions_shape_rejected(self):
        role = Role.objects.get(name='Développeur')
        response = self.client_super_admin.patch(
            f'/api/v1/roles/{role.id}/', {'permissions': {'projets': 'voir'}}, format='json',
        )
        self.assertEqual(response.status_code, 400)


class MePhoneTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(email='tel@sokensdigital.com', first_name='Tel')
        self.client_user = APIClient()
        self.client_user.force_authenticate(user=self.user)

    def test_local_gabon_number_is_normalized(self):
        response = self.client_user.patch('/api/v1/auth/me/', {'phone': '077 12 34 56'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.phone, '+24177123456')

    def test_invalid_number_rejected(self):
        response = self.client_user.patch('/api/v1/auth/me/', {'phone': 'abc'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('phone', response.json())
