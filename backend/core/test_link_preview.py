from unittest.mock import MagicMock, patch

from django.core.cache import cache
from rest_framework.test import APIClient, APITestCase

from core.link_preview import UnsafeURL, _check_url
from core.models import User


def _addr(ip):
    return [(2, 1, 6, '', (ip, 443))]


class LinkPreviewSecurityTests(APITestCase):
    def test_internal_addresses_are_refused(self):
        for ip in ('127.0.0.1', '10.0.0.5', '192.168.1.1', '169.254.169.254', '::1'):
            with patch('core.link_preview.socket.getaddrinfo', return_value=_addr(ip)):
                with self.assertRaises(UnsafeURL):
                    _check_url('https://exemple.com/')
        for url in ('ftp://exemple.com', 'https://exemple.com:8080/', 'https://u:p@exemple.com/', 'javascript:alert(1)'):
            with self.assertRaises(UnsafeURL):
                _check_url(url)

    def test_redirect_to_internal_address_is_refused(self):
        cache.clear()
        user = User.objects.create(email='lp@x.dev')
        api = APIClient()
        api.force_authenticate(user=user)

        def resolve(host, *a, **k):
            return _addr('93.184.216.34' if host == 'public.example' else '10.0.0.1')

        redirect = MagicMock(is_redirect=True, status_code=302, headers={'Location': 'http://internal.example/admin'})
        with patch('core.link_preview.socket.getaddrinfo', side_effect=resolve), \
                patch('core.link_preview.requests.Session.get', return_value=redirect):
            res = api.get('/api/v1/chat/link-preview/', {'url': 'https://public.example/'})
        self.assertEqual(res.status_code, 400)

    def test_preview_extracts_open_graph(self):
        cache.clear()
        user = User.objects.create(email='lp2@x.dev')
        api = APIClient()
        api.force_authenticate(user=user)
        page = MagicMock(is_redirect=False, status_code=200, encoding='utf-8',
                         headers={'Content-Type': 'text/html; charset=utf-8'})
        page.iter_content.return_value = [
            b'<html><head><meta property="og:title" content="Soken&#39;s Digital">'
            b'<meta property="og:description" content="Agence web"><meta property="og:image" content="/logo.png">'
            b'</head></html>'
        ]
        with patch('core.link_preview.socket.getaddrinfo', return_value=_addr('93.184.216.34')), \
                patch('core.link_preview.requests.Session.get', return_value=page):
            res = api.get('/api/v1/chat/link-preview/', {'url': 'https://sokensdigital.com/'})
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body['title'], "Soken's Digital")
        self.assertEqual(body['image'], 'https://sokensdigital.com/logo.png')
        self.assertEqual(body['site'], 'sokensdigital.com')

    def test_requires_authentication(self):
        self.assertEqual(APIClient().get('/api/v1/chat/link-preview/', {'url': 'https://a.com'}).status_code, 401)


class SocialPreviewTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.api = APIClient()
        self.api.force_authenticate(user=User.objects.create(email='soc@x.dev'))

    def test_tiktok_uses_oembed(self):
        oembed = MagicMock(is_redirect=False, status_code=200, encoding='utf-8', headers={'Content-Type': 'application/json'})
        oembed.iter_content.return_value = [b'{"title": "Ma video", "author_name": "@sokens", "provider_name": "TikTok", "thumbnail_url": "https://p16.tiktokcdn.com/x.jpg"}']
        with patch('core.link_preview.socket.getaddrinfo', return_value=_addr('93.184.216.34')), \
                patch('core.link_preview.requests.Session.get', return_value=oembed):
            res = self.api.get('/api/v1/chat/link-preview/', {'url': 'https://www.tiktok.com/@sokens/video/1'})
        body = res.json()
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(body['title'], 'Ma video')
        self.assertEqual(body['platform'], 'TikTok')
        self.assertEqual(body['image'], 'https://p16.tiktokcdn.com/x.jpg')

    def test_blocked_social_network_still_gives_a_card(self):
        refused = MagicMock(is_redirect=False, status_code=403, headers={'Content-Type': 'text/html'})
        with patch('core.link_preview.socket.getaddrinfo', return_value=_addr('93.184.216.34')), \
                patch('core.link_preview.requests.Session.get', return_value=refused):
            res = self.api.get('/api/v1/chat/link-preview/', {'url': 'https://www.instagram.com/p/abc/'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['platform'], 'Instagram')


class PinnedConnectionTests(APITestCase):
    def test_connection_rechecks_address_at_connect_time(self):
        """Rebinding DNS : même si la vérification préalable a vu une adresse
        publique, la connexion elle-même refuse une adresse interne."""
        from core.link_preview import _PinnedHTTPSConnection
        conn = _PinnedHTTPSConnection('rebind.example', 443)
        with patch('core.link_preview.socket.getaddrinfo', return_value=_addr('10.0.0.7')), \
                patch('core.link_preview.socket.create_connection') as connect:
            with self.assertRaises(UnsafeURL):
                conn._new_conn()
        connect.assert_not_called()

    def test_connects_to_the_vetted_address(self):
        from core.link_preview import _PinnedHTTPSConnection
        conn = _PinnedHTTPSConnection('public.example', 443)
        with patch('core.link_preview.socket.getaddrinfo', return_value=_addr('93.184.216.34')), \
                patch('core.link_preview.socket.create_connection') as connect:
            conn._new_conn()
        self.assertEqual(connect.call_args.args[0], ('93.184.216.34', 443))

    def test_session_uses_pinned_pools(self):
        from core.link_preview import _PinnedHTTPSPool, _session
        pool = _session().get_adapter('https://a.example/').poolmanager.connection_from_url('https://a.example/')
        self.assertIsInstance(pool, _PinnedHTTPSPool)
