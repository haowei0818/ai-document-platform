"""保護 API：提問頻率限制、上傳檔案大小限制、文件列表分頁。"""
import shutil
import tempfile
from unittest.mock import patch

import chromadb
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from . import rag_utils
from .models import Document
from .tests import FakeLLMService


class LimitsTestBase(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_root = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_root)
        cls._media_override.enable()
        cls.chroma = chromadb.EphemeralClient()
        rag_utils.set_chroma_client(cls.chroma)

    @classmethod
    def tearDownClass(cls):
        rag_utils.set_chroma_client(None)
        cls._media_override.disable()
        shutil.rmtree(cls._media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()                      # 頻率限制的計數存在 cache，每個測試從 0 開始
        for collection in self.chroma.list_collections():
            self.chroma.delete_collection(collection.name)
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, FakeLLMService)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = User.objects.create_user(username='limit_user', password='testpass123')
        self.client.force_authenticate(user=self.user)

    def _ask(self):
        return self.client.post(reverse('document-ask'), {'question': '問題'})


class AskRateLimitTests(LimitsTestBase):

    def test_ask_is_limited_per_user(self):
        with patch('documents.views.AskRateThrottle.THROTTLE_RATES', {'ask': '2/min'}):
            self.assertEqual(self._ask().status_code, status.HTTP_200_OK)
            self.assertEqual(self._ask().status_code, status.HTTP_200_OK)
            response = self._ask()
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn('detail', response.data)
        self.assertIn('Retry-After', response)

    def test_limit_is_counted_separately_for_each_user(self):
        with patch('documents.views.AskRateThrottle.THROTTLE_RATES', {'ask': '1/min'}):
            self._ask()
            other = User.objects.create_user(username='other_limit', password='testpass123')
            self.client.force_authenticate(user=other)
            self.assertEqual(self._ask().status_code, status.HTTP_200_OK)

    def test_default_rate_comes_from_settings(self):
        from .views import AskRateThrottle
        self.assertEqual(AskRateThrottle().get_rate(), '20/min')


@override_settings(TASKS={'default': {'BACKEND': 'django.tasks.backends.dummy.DummyBackend'}})
class UploadSizeLimitTests(LimitsTestBase):
    """只檢查收件；用 DummyBackend 讓 1 MB 的檔案不要真的切段、向量化（太慢）"""

    @override_settings(MAX_UPLOAD_SIZE_MB=1)
    def test_file_over_limit_rejected(self):
        big = SimpleUploadedFile('big.txt', b'a' * (1024 * 1024 + 1))
        response = self.client.post(reverse('document-upload'), {'title': '太大', 'file': big})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('1 MB', str(response.data['file']))
        self.assertFalse(Document.objects.exists())

    @override_settings(MAX_UPLOAD_SIZE_MB=1)
    def test_file_at_limit_accepted(self):
        ok = SimpleUploadedFile('ok.txt', b'a' * (1024 * 1024))
        response = self.client.post(reverse('document-upload'), {'title': '剛好', 'file': ok})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class DocumentListPaginationTests(LimitsTestBase):

    def _make_documents(self, count):
        for i in range(count):
            Document.objects.create(user=self.user, title=f'文件{i}',
                                    file=SimpleUploadedFile(f'{i}.txt', b'x'), status='ready')

    def test_list_is_paginated(self):
        self._make_documents(25)
        response = self.client.get(reverse('document-list'))
        self.assertEqual(response.data['count'], 25)
        self.assertEqual(len(response.data['results']), 20)
        self.assertIsNotNone(response.data['next'])

    def test_second_page(self):
        self._make_documents(25)
        response = self.client.get(reverse('document-list'), {'page': 2})
        self.assertEqual(len(response.data['results']), 5)
        self.assertIsNone(response.data['next'])

    def test_page_size_can_be_changed_but_has_a_maximum(self):
        self._make_documents(5)
        self.assertEqual(len(self.client.get(reverse('document-list'), {'page_size': 2}).data['results']), 2)
        self._make_documents(120)
        self.assertEqual(len(self.client.get(reverse('document-list'), {'page_size': 1000}).data['results']), 100)
