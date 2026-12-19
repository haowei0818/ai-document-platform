"""背景工作自動重試：AI 服務暫時不能用時，晚一點自動再試，不用使用者手動按「重新處理」。"""
from datetime import timedelta
from unittest.mock import patch

from django.tasks import default_task_backend
from django.test import override_settings
from django.utils import timezone

from .models import Document
from .tasks import MAX_ATTEMPTS, process_document_task
from .test_background import DUMMY_TASKS, BackgroundTestBase
from .tests import EmbedUnavailableLLMService, FailingLLMService


@override_settings(TASKS=DUMMY_TASKS)
class TaskRetryTests(BackgroundTestBase):

    def setUp(self):
        super().setUp()
        default_task_backend.clear()
        self.doc_id = self._upload().data['id']      # 只排進佇列、還沒處理
        default_task_backend.clear()

    def _run(self, llm_class, attempt=1):
        with patch('documents.rag_utils.LLMService', llm_class), self.assertLogs('documents', level='WARNING'):
            process_document_task.call(self.doc_id, attempt)

    def test_llm_unavailable_schedules_retry_and_stays_pending(self):
        before = timezone.now()
        self._run(EmbedUnavailableLLMService)

        self.assertEqual(Document.objects.get(id=self.doc_id).status, 'pending')   # 介面繼續顯示「處理中」
        self.assertEqual(self._chunk_ids(self.doc_id), [])                         # 不變條件 1
        [retry] = default_task_backend.results
        self.assertEqual(retry.args, [self.doc_id, 2])
        self.assertGreaterEqual(retry.task.run_after, before + timedelta(seconds=30))

    def test_retry_delay_grows(self):
        before = timezone.now()
        self._run(EmbedUnavailableLLMService, attempt=2)
        [retry] = default_task_backend.results
        self.assertEqual(retry.args, [self.doc_id, 3])
        self.assertGreaterEqual(retry.task.run_after, before + timedelta(seconds=120))

    def test_last_attempt_marks_failed(self):
        self._run(EmbedUnavailableLLMService, attempt=MAX_ATTEMPTS)
        self.assertEqual(Document.objects.get(id=self.doc_id).status, 'failed')
        self.assertEqual(default_task_backend.results, [])

    def test_other_errors_fail_immediately_without_retry(self):
        self._run(FailingLLMService)                   # 不是 AI 服務的問題（例如檔案壞掉），重試也沒用
        self.assertEqual(Document.objects.get(id=self.doc_id).status, 'failed')
        self.assertEqual(default_task_backend.results, [])


class ImmediateBackendNoRetryTests(BackgroundTestBase):
    """immediate 模式沒辦法「晚一點再做」，維持原本行為：直接標記 failed。"""

    def test_llm_unavailable_marks_failed(self):
        with patch('documents.rag_utils.LLMService', EmbedUnavailableLLMService), \
                self.assertLogs('documents', level='WARNING'):
            response = self._upload()
        self.assertEqual(response.data['status'], 'failed')
