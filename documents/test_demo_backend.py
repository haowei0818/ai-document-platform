"""展示模式（LLM_BACKEND=fake）：不需要 API key、不打網路，整條上傳 → 問答流程照樣跑得通。"""
import shutil
import tempfile

import chromadb
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from . import rag_utils
from .llm_service import LLMService


@override_settings(LLM_BACKEND='fake')
class FakeBackendServiceTests(SimpleTestCase):

    def test_embed_returns_fixed_size_vector(self):
        vector = LLMService().embed('台北市信義區')
        self.assertEqual(len(vector), 256)
        self.assertTrue(all(isinstance(v, float) for v in vector))

    def test_embed_is_deterministic(self):
        self.assertEqual(LLMService().embed('同一句話'), LLMService().embed('同一句話'))

    def test_similar_text_is_closer_than_unrelated_text(self):
        llm = LLMService()

        def similarity(a, b):
            return sum(x * y for x, y in zip(llm.embed(a), llm.embed(b)))

        question = '公司在哪裡？'
        related = '公司位於台北市信義區松仁路100號。'
        unrelated = 'Python 是一種程式語言。'
        self.assertGreater(similarity(question, related), similarity(question, unrelated))

    def test_generate_answers_from_document_context_with_demo_label(self):
        prompt = '說明\n\n文件內容：\n公司位於台北市信義區。\n\n問題：公司在哪裡？'
        answer = LLMService().generate(prompt)
        self.assertIn('展示模式', answer)
        self.assertIn('公司位於台北市信義區', answer)

    def test_fake_backend_still_writes_call_log(self):
        with self.assertLogs('documents.llm_service', level='INFO') as logs:
            LLMService().embed('文字')
        self.assertIn('llm_call operation=embed', logs.output[0])
        self.assertIn('success=True', logs.output[0])

    def test_unknown_backend_raises_clear_error(self):
        with override_settings(LLM_BACKEND='nope'):
            with self.assertRaises(ValueError):
                LLMService().embed('文字')


@override_settings(LLM_BACKEND='fake')
class FakeBackendEndToEndTests(APITestCase):
    """不 patch LLMService，直接走真正的程式路徑（只把 Chroma 換成記憶體模式）"""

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
        cache.clear()   # 提問頻率限制的計數存在 cache，每個測試從 0 開始
        for collection in self.chroma.list_collections():
            self.chroma.delete_collection(collection.name)
        self.user = User.objects.create_user(username='demo', password='testpass123')
        self.client.force_authenticate(user=self.user)

    def test_upload_then_ask_returns_answer_and_source(self):
        file = SimpleUploadedFile('company.txt', '公司位於台北市信義區松仁路100號。'.encode('utf-8'))
        upload = self.client.post(reverse('document-upload'), {'title': '公司資訊', 'file': file})
        self.assertEqual(upload.data['status'], 'ready')

        response = self.client.post(reverse('document-ask'), {'question': '公司在哪裡？'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('松仁路', response.data['answer'])
        self.assertEqual(response.data['sources'], [{'document_id': upload.data['id'], 'title': '公司資訊'}])
