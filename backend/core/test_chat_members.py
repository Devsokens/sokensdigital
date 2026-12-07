from unittest.mock import patch

from rest_framework.test import APIClient, APITestCase

from core.constants import ROLE_DEVELOPER, ROLE_RESPONSABLE_OPERATIONS, ROLE_SUPER_ADMIN
from core.models import Department, Role, User

URL = '/api/v1/chat/rooms/dept-1/members/'


def _user(email, uid, *roles, **extra):
    user = User.objects.create(email=email, firebase_uid=uid, **extra)
    for role in roles:
        user.roles.add(Role.objects.get_or_create(name=role)[0])
    return user


def _client(user):
    api = APIClient()
    api.force_authenticate(user=user)
    return api


class ChatRoomMembersTests(APITestCase):
    def setUp(self):
        self.dept = Department.objects.create(name='Tech', color='#000')
        self.room = {'roomType': 'DEPARTMENT', 'departmentId': str(self.dept.id), 'name': 'Salon Tech', 'extraMemberUids': ['u-guest']}
        self.dev = _user('dev@x.dev', 'u-dev', ROLE_DEVELOPER, department=self.dept)
        self.guest = _user('guest@x.dev', 'u-guest', ROLE_DEVELOPER)
        self.ops = _user('ops@x.dev', 'u-ops', ROLE_RESPONSABLE_OPERATIONS)
        self.sa = _user('sa@x.dev', 'u-sa', ROLE_SUPER_ADMIN)
        self.gerant = _user('ger@x.dev', 'u-ger', is_gerant=True)
        self.newbie = _user('new@x.dev', 'u-new', ROLE_DEVELOPER)

    @patch('core.views._can_access_room', return_value=True)
    def test_member_list_includes_department_and_added(self, _access):
        with patch('core.firestore_client.get_chat_room', return_value=self.room):
            body = _client(self.dev).get(URL).json()
        sources = {m['uid']: m['source'] for m in body['members']}
        self.assertEqual(sources['u-dev'], 'département')
        self.assertEqual(sources['u-guest'], 'ajouté')
        self.assertFalse(body['can_manage'])

    @patch('core.notifications.notify')
    @patch('core.firestore_client.update_chat_room_extra_members')
    @patch('core.views._can_access_room', return_value=True)
    def test_only_ops_or_gerant_can_add(self, _access, update, _notify):
        with patch('core.firestore_client.get_chat_room', return_value=self.room):
            for user in (self.dev, self.sa):
                self.assertEqual(_client(user).post(URL, {'uids': ['u-new']}, format='json').status_code, 403)
            update.assert_not_called()
            for user in (self.ops, self.gerant):
                self.assertEqual(_client(user).post(URL, {'uids': ['u-new']}, format='json').status_code, 200)
        update.assert_called_with('dept-1', add=['u-new'])

    @patch('core.firestore_client.update_chat_room_extra_members')
    @patch('core.views._can_access_room', return_value=True)
    def test_company_and_direct_rooms_are_closed(self, _access, update):
        for room in ({'roomType': 'COMPANY'}, {'roomType': 'DIRECT', 'memberUids': ['u-ops', 'u-dev']}):
            with patch('core.firestore_client.get_chat_room', return_value=room):
                self.assertEqual(_client(self.ops).post(URL, {'uids': ['u-new']}, format='json').status_code, 400)
        update.assert_not_called()

    def test_added_member_can_read_room(self):
        from core.firestore_client import user_can_read_chat_room
        self.assertTrue(user_can_read_chat_room('u-guest', self.room))
        self.assertFalse(user_can_read_chat_room('u-guest', {'roomType': 'DIRECT', 'memberUids': ['a', 'b'], 'extraMemberUids': ['u-guest']}))
