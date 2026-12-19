import shutil
import tempfile
from unittest.mock import patch

import chromadb
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from . import rag_utils
from .llm_service import LLMUnavailableError
from .models import Document


class FakeLLMService:
    """測試用的假總機：不打網路、不需要 API key、每次結果都一樣"""

    def embed(self, text):
        return [float(len(text)), 1.0, 0.0]

    def generate(self, prompt):
        return '這是測試用的假回答'


class FailingLLMService(FakeLLMService):
    """一打電話就失敗"""

    def embed(self, text):
        raise RuntimeError('模擬 LLM 失敗')


class FailOnSecondEmbedLLMService(FakeLLMService):
    """第 1 段成功、第 2 段才失敗：模擬處理到一半壞掉"""

    def __init__(self):
        self.calls = 0

    def embed(self, text):
        self.calls += 1
        if self.calls >= 2:
            raise RuntimeError('模擬處理到一半失敗')
        return super().embed(text)


class EmbedUnavailableLLMService(FakeLLMService):
    """向量化時丟出統一例外：模擬 T4 的 LLMService 重試用完後的行為"""

    def embed(self, text):
        raise LLMUnavailableError('LLM 服務暫時無法使用')


# 故意把敏感資訊塞進例外訊息，用來檢查回應有沒有洩漏
SECRET_ERROR_MESSAGE = 'gemini-3.6-flash AIzaFAKEKEY123 Traceback (most recent call last)'


class GenerateUnavailableLLMService(FakeLLMService):
    """向量化成功、生成時才丟出統一例外"""

    def generate(self, prompt):
        raise LLMUnavailableError(SECRET_ERROR_MESSAGE)


class DocumentTests(APITestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 上傳的檔案存到暫存資料夾，不留在專案的 media/
        cls._media_root = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media_root)
        cls._media_override.enable()
        # Chroma 換成記憶體倉庫，不寫硬碟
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
        # 擦黑板：每個測試開始前清空 Chroma
        for collection in self.chroma.list_collections():
            self.chroma.delete_collection(collection.name)

        # 上傳（rag_utils）和問答（views）兩個使用的地方都要換成假總機
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, FakeLLMService)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.user_a = User.objects.create_user(username='user_a', password='testpass123')
        self.user_b = User.objects.create_user(username='user_b', password='testpass123')

    def _upload(self, title='我的文件', content='測試內容', extra=None):
        file = SimpleUploadedFile('test.txt', content.encode('utf-8'))
        data = {'title': title, 'file': file, **(extra or {})}
        return self.client.post(reverse('document-upload'), data)

    def _use_llm(self, llm_class):
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, llm_class)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _chunk_ids(self, document_id):
        return rag_utils.get_chroma_collection().get(where={'document_id': document_id})['ids']

    # ---------- T3：上傳處理狀態 ----------

    def test_upload_sets_status_ready(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'ready')
        self.assertEqual(Document.objects.get(id=response.data['id']).status, 'ready')

    def test_upload_llm_failure_marks_failed(self):
        self._use_llm(FailingLLMService)
        self.client.force_authenticate(user=self.user_a)
        with self.assertLogs('documents.rag_utils', level='ERROR') as logs:
            response = self._upload()
        self.assertIn(f"document_id={response.data['id']}", logs.output[0])  # 錯誤有被記錄
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'failed')
        doc = Document.objects.get(id=response.data['id'])  # 文件仍然保留
        self.assertEqual(doc.status, 'failed')
        self.assertEqual(self._chunk_ids(doc.id), [])

    def test_upload_partial_failure_leaves_no_chunks(self):
        self._use_llm(FailOnSecondEmbedLLMService)
        self.client.force_authenticate(user=self.user_a)
        with self.assertLogs('documents.rag_utils', level='ERROR'):
            response = self._upload(content='長' * 1200)  # 超過 500 字，會切成好幾段
        self.assertEqual(response.data['status'], 'failed')
        self.assertEqual(self._chunk_ids(response.data['id']), [])

    def test_failed_document_not_in_ask_sources(self):
        self.client.force_authenticate(user=self.user_a)
        self._use_llm(FailOnSecondEmbedLLMService)
        with self.assertLogs('documents.rag_utils', level='ERROR'):
            self._upload('失敗的文件', '失' * 1200)
        self._use_llm(FakeLLMService)
        self._upload('正常的文件', '正常內容')

        response = self.client.post(reverse('document-ask'), {'question': '問題'})
        source_titles = [s['title'] for s in response.data['sources']]
        self.assertNotIn('失敗的文件', source_titles)

    def test_upload_ignores_client_status(self):
        self._use_llm(FailingLLMService)
        self.client.force_authenticate(user=self.user_a)
        with self.assertLogs('documents.rag_utils', level='ERROR'):
            response = self._upload(extra={'status': 'ready'})
        self.assertEqual(response.data['status'], 'failed')
        self.assertEqual(Document.objects.get(id=response.data['id']).status, 'failed')

    def test_list_shows_status(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload()
        response = self.client.get(reverse('document-list'))
        self.assertEqual(response.data['results'][0]['status'], 'ready')

    # ---------- 上傳檔案格式檢查 ----------

    def _upload_named(self, filename, content='測試內容'):
        file = SimpleUploadedFile(filename, content.encode('utf-8'))
        return self.client.post(reverse('document-upload'), {'title': '檔案', 'file': file})

    def test_upload_unsupported_extension_rejected(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload_named('notes.md')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('file', response.data)
        self.assertFalse(Document.objects.exists())          # 不會留下一筆 failed 文件

    def test_upload_file_without_extension_rejected(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload_named('README')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upload_uppercase_extension_accepted(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload_named('NOTES.TXT')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'ready')   # 大寫副檔名也讀得出內容

    def test_list_newest_first(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload('第一份')
        self._upload('第二份')
        titles = [d['title'] for d in self.client.get(reverse('document-list')).data['results']]
        self.assertEqual(titles, ['第二份', '第一份'])

    # ---------- T5：手動重新處理 ----------

    def _reprocess(self, document_id):
        return self.client.post(reverse('document-reprocess', args=[document_id]))

    def test_reprocess_failed_document_becomes_ready(self):
        self.client.force_authenticate(user=self.user_a)
        self._use_llm(FailingLLMService)
        with self.assertLogs('documents.rag_utils', level='ERROR'):
            doc_id = self._upload().data['id']          # 先做出一份 failed 文件

        self._use_llm(FakeLLMService)                   # 隔天：LLM 恢復正常
        response = self._reprocess(doc_id)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'ready')
        self.assertEqual(Document.objects.get(id=doc_id).status, 'ready')

        # 驗收條件「可以問答」：問答結果的來源裡要有這份文件
        response = self.client.post(reverse('document-ask'), {'question': '問題'})
        self.assertIn('我的文件', [s['title'] for s in response.data['sources']])

    def test_reprocess_twice_is_idempotent(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload(content='長' * 1200).data['id']   # 會切成好幾段
        first_count = len(self._chunk_ids(doc_id))

        self._reprocess(doc_id)
        self._reprocess(doc_id)

        self.assertGreater(first_count, 1)                        # 確認真的有多段，測試才有意義
        self.assertEqual(len(self._chunk_ids(doc_id)), first_count)

    def test_reprocess_unauthenticated(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload().data['id']

        self.client.force_authenticate(user=None)            # 登出
        response = self._reprocess(doc_id)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_reprocess_other_users_document(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload().data['id']

        self.client.force_authenticate(user=self.user_b)     # 換成別人
        response = self._reprocess(doc_id)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Document.objects.get(id=doc_id).status, 'ready')   # 別人的文件沒有被動到

    def test_reprocess_failure_marks_failed_without_chunks(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload(content='長' * 1200).data['id']   # 先成功上傳，Chroma 裡有 chunk

        self._use_llm(FailOnSecondEmbedLLMService)                # 重新處理時，第 2 段才失敗
        with self.assertLogs('documents.rag_utils', level='ERROR'):
            response = self._reprocess(doc_id)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'failed')
        self.assertEqual(Document.objects.get(id=doc_id).status, 'failed')
        self.assertEqual(self._chunk_ids(doc_id), [])             # 舊的和寫到一半的都沒有殘留

    # ---------- T6：問答時 LLM 失敗回 503 ----------

    def test_ask_embed_failure_returns_503(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload()                                   # 先用正常的假總機上傳
        self._use_llm(EmbedUnavailableLLMService)        # 問答時才壞掉

        with self.assertLogs('documents.views', level='ERROR'):
            response = self.client.post(reverse('document-ask'), {'question': '問題'})

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {
            'code': 'llm_unavailable',
            'detail': 'AI 服務暫時無法使用，請稍後再試。',
        })

    def test_ask_generate_failure_returns_503_without_leaking(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload()
        self._use_llm(GenerateUnavailableLLMService)

        with self.assertLogs('documents.views', level='ERROR'):
            response = self.client.post(reverse('document-ask'), {'question': '問題'})

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data['code'], 'llm_unavailable')

        body = response.content.decode('utf-8')        # 回應的原始內容（真正送到使用者手上的文字）
        for secret in ['gemini-3.6-flash', 'AIzaFAKEKEY123', 'Traceback']:
            self.assertNotIn(secret, body)

    def test_upload_success(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_upload_unauthenticated(self):
        response = self._upload()
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_list_success(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload()
        response = self.client.get(reverse('document-list'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_list_unauthenticated(self):
        response = self.client.get(reverse('document-list'))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_list_only_shows_own_documents(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload()

        self.client.force_authenticate(user=self.user_b)
        response = self.client.get(reverse('document-list'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 0)

    def test_delete_success(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload()
        doc_id = response.data['id']
        response = self.client.delete(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_delete_unauthenticated(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload()
        doc_id = response.data['id']

        self.client.force_authenticate(user=None)
        response = self.client.delete(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_delete_other_users_document(self):
        self.client.force_authenticate(user=self.user_a)
        response = self._upload()
        doc_id = response.data['id']

        self.client.force_authenticate(user=self.user_b)
        response = self.client.delete(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_removes_document_chunks(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload().data['id']
        other_id = self._upload('其他文件', '其他內容').data['id']

        self.client.delete(reverse('document-delete', args=[doc_id]))

        collection = rag_utils.get_chroma_collection()
        self.assertEqual(collection.get(where={'document_id': doc_id})['ids'], [])
        self.assertNotEqual(collection.get(where={'document_id': other_id})['ids'], [])

    def test_deleted_document_not_in_ask_sources(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload('要刪的文件', '公司地址位於台北市').data['id']
        self.client.delete(reverse('document-delete', args=[doc_id]))

        response = self.client.post(reverse('document-ask'), {'question': '公司在哪裡?'})
        source_titles = [s['title'] for s in response.data['sources']]
        self.assertNotIn('要刪的文件', source_titles)

    def test_delete_does_not_affect_other_users_chunks(self):
        self.client.force_authenticate(user=self.user_b)
        b_doc_id = self._upload('B的文件', 'B的內容').data['id']
        self.client.force_authenticate(user=self.user_a)
        a_doc_id = self._upload().data['id']

        self.client.delete(reverse('document-delete', args=[a_doc_id]))

        collection = rag_utils.get_chroma_collection()
        self.assertNotEqual(collection.get(where={'document_id': b_doc_id})['ids'], [])

    def test_delete_document_without_chunks(self):
        self.client.force_authenticate(user=self.user_a)
        doc_id = self._upload().data['id']
        rag_utils.delete_document_chunks(doc_id)  # 模擬「Chroma 裡本來就沒有向量」

        response = self.client.delete(reverse('document-delete', args=[doc_id]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_ask_success(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload('公司地址文件', '公司地址位於台北市信義區松仁路100號。')

        response = self.client.post(reverse('document-ask'), {'question': '公司在哪裡?'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('answer', response.data)
        self.assertTrue(len(response.data['answer']) > 0)
        source_titles = [s['title'] for s in response.data['sources']]
        self.assertIn('公司地址文件', source_titles)

    def test_ask_unauthenticated(self):
        response = self.client.post(reverse('document-ask'), {'question': '隨便問一個問題'})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_ask_does_not_leak_other_users_documents(self):
        self.client.force_authenticate(user=self.user_a)
        self._upload('A的秘密文件', '特殊通關密語是紫色的獨角獸在跳舞。')

        self.client.force_authenticate(user=self.user_b)
        response = self.client.post(reverse('document-ask'), {'question': '特殊通關密語是什麼?'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        source_titles = [s['title'] for s in response.data['sources']]
        self.assertNotIn('A的秘密文件', source_titles)


class DocumentStatusMigrationTests(TransactionTestCase):
    """用時光機測 migration：倒帶到沒有 status 的過去，放一份舊文件，再快轉回來。"""

    before = [('documents', '0002_alter_document_file')]
    after = [('documents', '0003_document_status')]

    def tearDown(self):
        # 不管測試成功或失敗，都把資料庫結構還原到最新版，避免影響其他測試
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_documents_become_ready(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old_apps = executor.loader.project_state(self.before).apps
        OldUser = old_apps.get_model('auth', 'User')
        OldDocument = old_apps.get_model('documents', 'Document')
        user = OldUser.objects.create(username='old_user')
        OldDocument.objects.create(user=user, title='舊文件', file='uploads/old.txt')

        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.after)
        new_apps = executor.loader.project_state(self.after).apps
        NewDocument = new_apps.get_model('documents', 'Document')
        self.assertEqual(NewDocument.objects.get(title='舊文件').status, 'ready')
