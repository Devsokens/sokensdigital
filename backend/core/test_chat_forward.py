from unittest.mock import patch

from rest_framework.test import APIClient, APITestCase

from core.models import User

URL = '/api/v1/chat/forward-attachment/'
PATH = 'chat-attachments/roomA/12345678-1234-1234-1234-123456789abc.pdf'


class ChatForwardAttachmentTests(APITestCase):
    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(user=User.objects.create(email='fw@x.dev', firebase_uid='uid-fw'))

    @patch('core.storage.copy_chat_attachment', return_value='chat-attachments/roomB/new.pdf')
    @patch('core.firestore_client.get_chat_message', return_value={'attachment': {'path': PATH, 'name': 'devis.pdf', 'size': 10, 'contentType': 'application/pdf'}})
    @patch('core.views._can_access_room', return_value=True)
    def test_copies_into_target_room(self, _access, _msg, copy):
        res = self.api.post(URL, {'from_room': 'roomA', 'message': 'm1', 'to_room': 'roomB'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['path'], 'chat-attachments/roomB/new.pdf')
        copy.assert_called_once_with(PATH, 'roomB', 'application/pdf')

    @patch('core.storage.copy_chat_attachment')
    @patch('core.views._can_access_room', side_effect=lambda user, room: room == 'roomA')
    def test_needs_access_to_both_rooms(self, _access, copy):
        res = self.api.post(URL, {'from_room': 'roomA', 'message': 'm1', 'to_room': 'secret'}, format='json')
        self.assertEqual(res.status_code, 403)
        copy.assert_not_called()

    @patch('core.storage.copy_chat_attachment')
    @patch('core.firestore_client.get_chat_message', return_value={'attachment': {'path': 'chat-attachments/autre/x.pdf'}})
    @patch('core.views._can_access_room', return_value=True)
    def test_refuses_file_of_another_room(self, _access, _msg, copy):
        res = self.api.post(URL, {'from_room': 'roomA', 'message': 'm1', 'to_room': 'roomB'}, format='json')
        self.assertEqual(res.status_code, 400)
        copy.assert_not_called()
