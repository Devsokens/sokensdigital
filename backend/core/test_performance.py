"""Compteur de changements et journal des requêtes lentes (core.performance)."""
from rest_framework.test import APIClient, APITestCase

from core.models import Department


class ChangesEndpointTests(APITestCase):
    def test_version_changes_after_a_write_only(self):
        client = APIClient()
        first = client.get('/api/v1/changes/')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first['Cache-Control'], 'no-store')
        same = client.get('/api/v1/changes/').json()['v']
        self.assertEqual(first.json()['v'], same)

        Department.objects.create(name='Test perf')
        self.assertNotEqual(client.get('/api/v1/changes/').json()['v'], same)

    def test_public_without_token(self):
        response = APIClient().get('/api/v1/changes/', HTTP_AUTHORIZATION='Bearer invalide')
        self.assertEqual(response.status_code, 200)
