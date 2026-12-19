"""文件改成背景處理：上傳 / 重新處理只負責「收件 + 排進佇列」，由背景工作（task）切段、向量化。"""
import shutil
import tempfile
from unittest.mock import patch

import chromadb
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.tasks import default_task_backend
from django.test import override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from . import rag_utils
from .models import Document
from .tasks import process_document_task
from .tests import FakeLLMService

DUMMY_TASKS = {'default': {'BACKEND': 'django.tasks.backends.dummy.DummyBackend'}}


class BackgroundTestBase(APITestCase):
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
        for collection in self.chroma.list_collections():
            self.chroma.delete_collection(collection.name)
        patcher = patch('documents.rag_utils.LLMService', FakeLLMService)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user(username='bg_user', password='testpass123')
        self.client.force_authenticate(user=self.user)

    def _upload(self, content='背景處理的內容'):
        file = SimpleUploadedFile('bg.txt', content.encode('utf-8'))
        return self.client.post(reverse('document-upload'), {'title': '背景文件', 'file': file})

    def _chunk_ids(self, document_id):
        return rag_utils.get_chroma_collection().get(where={'document_id': document_id})['ids']


@override_settings(TASKS=DUMMY_TASKS)
class QueuedProcessingTests(BackgroundTestBase):
    """DummyBackend：工作只會被排進佇列、不會執行，用來確認 API 不會自己同步處理。"""

    def setUp(self):
        super().setUp()
        default_task_backend.clear()

    def test_upload_returns_pending_and_enqueues_task(self):
        response = self._upload()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(self._chunk_ids(response.data['id']), [])        # 還沒處理
        [queued] = default_task_backend.results
        self.assertEqual(queued.task.name, process_document_task.name)
        self.assertEqual(queued.args, [response.data['id']])

    def test_worker_processes_queued_document(self):
        doc_id = self._upload().data['id']
        process_document_task.call(doc_id)            # 模擬背景 worker 執行這個工作
        self.assertEqual(Document.objects.get(id=doc_id).status, 'ready')
        self.assertGreater(len(self._chunk_ids(doc_id)), 0)

    def test_reprocess_returns_pending_and_enqueues_task(self):
        doc_id = self._upload().data['id']
        process_document_task.call(doc_id)
        default_task_backend.clear()

        response = self.client.post(reverse('document-reprocess', args=[doc_id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(Document.objects.get(id=doc_id).status, 'pending')
        self.assertEqual(self._chunk_ids(doc_id), [])     # 不變條件 1：pending 文件沒有 chunk
        self.assertEqual(len(default_task_backend.results), 1)


class TaskEdgeCaseTests(BackgroundTestBase):

    def test_task_for_deleted_document_does_nothing(self):
        process_document_task.call(999999)            # 文件在排隊期間被刪掉了：不能報錯

    def test_document_deleted_while_processing_leaves_no_chunks(self):
        doc = Document.objects.create(
            user=self.user, title='處理中被刪', file=SimpleUploadedFile('x.txt', ('長' * 1200).encode()),
        )

        class DeleteDuringEmbed(FakeLLMService):
            calls = 0

            def embed(self, text):
                DeleteDuringEmbed.calls += 1
                if DeleteDuringEmbed.calls == 2:
                    Document.objects.filter(id=doc.id).delete()   # 使用者在處理到一半時按了刪除
                return super().embed(text)

        with patch('documents.rag_utils.LLMService', DeleteDuringEmbed):
            process_document_task.call(doc.id)

        self.assertFalse(Document.objects.filter(id=doc.id).exists())
        self.assertEqual(self._chunk_ids(doc.id), [])     # 不能留下沒有主人的 chunk


class DocumentDetailTests(BackgroundTestBase):
    """GET /api/documents/<id>/：介面用它查詢單一文件的處理狀態。"""

    def test_get_own_document(self):
        doc_id = self._upload().data['id']
        response = self.client.get(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'ready')

    def test_get_other_users_document_returns_404(self):
        doc_id = self._upload().data['id']
        other = User.objects.create_user(username='other', password='testpass123')
        self.client.force_authenticate(user=other)
        response = self.client.get(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
