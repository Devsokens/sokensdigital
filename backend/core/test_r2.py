"""Bascule du stockage vers Cloudflare R2 (core.r2 + core.storage)."""
import os
from io import BytesIO
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from core import r2, storage

R2_ENV = {
    'R2_ACCOUNT_ID': 'acc', 'R2_ACCESS_KEY_ID': 'id', 'R2_SECRET_ACCESS_KEY': 'secret',
    'R2_PUBLIC_BUCKET': 'sokens-public', 'R2_PRIVATE_BUCKET': 'sokens-private',
    'R2_PUBLIC_BASE_URL': 'https://files.example.com/',
}


class R2SwitchTests(SimpleTestCase):
    def test_disabled_without_flag(self):
        with patch.dict(os.environ, R2_ENV, clear=False):
            os.environ.pop('STORAGE_BACKEND', None)
            self.assertTrue(r2.r2_configured())
            self.assertFalse(r2.r2_enabled())

    def test_disabled_without_credentials(self):
        with patch.dict(os.environ, {'STORAGE_BACKEND': 'r2'}, clear=True):
            self.assertFalse(r2.r2_enabled())


@patch.dict(os.environ, {**R2_ENV, 'STORAGE_BACKEND': 'r2'})
class R2StorageTests(SimpleTestCase):
    def setUp(self):
        self.s3 = MagicMock()
        self.s3.generate_presigned_url.return_value = 'https://acc.r2.cloudflarestorage.com/signed'
        patcher = patch('core.r2.client', return_value=self.s3)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_public_upload_goes_to_public_bucket_with_cdn_cache(self):
        url = storage._upload_bytes(b'img', 'image/webp', '.webp', 'partners')
        kwargs = self.s3.put_object.call_args.kwargs
        self.assertEqual(kwargs['Bucket'], 'sokens-public')
        self.assertTrue(kwargs['Key'].startswith('site-content/partners/'))
        self.assertEqual(kwargs['CacheControl'], r2.IMMUTABLE_CACHE)
        self.assertEqual(kwargs['IfNoneMatch'], '*')
        self.assertEqual(url, f"https://files.example.com/{kwargs['Key']}")

    def test_private_upload_keeps_supabase_path_layout(self):
        path = storage._upload_to_private_bucket('pieces_jointes', b'pdf', 'application/pdf', '.pdf', 'leads/42')
        self.assertTrue(path.startswith('leads/42/'))
        kwargs = self.s3.put_object.call_args.kwargs
        self.assertEqual(kwargs['Bucket'], 'sokens-private')
        self.assertEqual(kwargs['Key'], f'pieces_jointes/{path}')

    def test_signing_is_local_and_capped_at_seven_days(self):
        url = storage._sign_private_url('pieces_jointes', 'leads/42/a.pdf', 30 * 24 * 3600)
        self.assertEqual(url, 'https://acc.r2.cloudflarestorage.com/signed')
        kwargs = self.s3.generate_presigned_url.call_args.kwargs
        self.assertEqual(kwargs['Params']['Key'], 'pieces_jointes/leads/42/a.pdf')
        self.assertEqual(kwargs['Params']['ResponseContentDisposition'], 'attachment')
        self.assertEqual(kwargs['ExpiresIn'], 7 * 24 * 3600)

    def test_django_storage_backend_uses_documents_prefix(self):
        backend = storage.SupabasePrivateStorage()
        name = backend._save('cheque.pdf', SimpleUploadedFile('cheque.pdf', b'%PDF'))
        self.assertEqual(self.s3.put_object.call_args.kwargs['Key'], f'documents/{name}')
        backend.url(name)
        self.assertEqual(self.s3.generate_presigned_url.call_args.kwargs['Params']['Key'], f'documents/{name}')
        self.s3.get_object.return_value = {'Body': BytesIO(b'%PDF')}
        self.assertEqual(backend._open(name).read(), b'%PDF')
        backend.delete(name)
        self.assertEqual(self.s3.delete_object.call_args.kwargs['Key'], f'documents/{name}')
