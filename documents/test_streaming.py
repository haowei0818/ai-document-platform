"""回答串流（streaming）：回答一段一段送到瀏覽器，像打字一樣出現，不用等整段生成完。

格式是 SSE（Server-Sent Events，伺服器推送事件），每個事件長這樣：
    event: delta
    data: {"text": "公司位於"}
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from google.genai import errors
from rest_framework import status

from .llm_service import LLMService, LLMUnavailableError
from .test_background import BackgroundTestBase
from .tests import SECRET_ERROR_MESSAGE, EmbedUnavailableLLMService, FakeLLMService


def parse_sse(body):
    """把 SSE 文字拆成 [(事件名稱, 資料), ...]"""
    events = []
    for block in body.strip().split('\n\n'):
        lines = dict(line.split(': ', 1) for line in block.split('\n'))
        events.append((lines['event'], json.loads(lines['data'])))
    return events


class StreamingLLM(FakeLLMService):
    def generate_stream(self, prompt):
        yield '這是'
        yield '串流的'
        yield '回答'


class BreaksMidStreamLLM(FakeLLMService):
    def generate_stream(self, prompt):
        yield '前半段'
        raise LLMUnavailableError(SECRET_ERROR_MESSAGE)


class FailsBeforeStreamLLM(FakeLLMService):
    def generate_stream(self, prompt):
        raise LLMUnavailableError(SECRET_ERROR_MESSAGE)
        yield  # pragma: no cover（讓它成為 generator）


class AskStreamApiTests(BackgroundTestBase):

    def setUp(self):
        super().setUp()
        cache.clear()

    def _use(self, llm_class):
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, llm_class)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ask_stream(self, question='問題'):
        return self.client.post(reverse('document-ask-stream'), {'question': question}, format='json')

    def _events(self, response):
        return parse_sse(b''.join(response.streaming_content).decode())

    def test_streams_sources_then_text_then_done(self):
        self._use(StreamingLLM)
        doc_id = self._upload().data['id']
        response = self._ask_stream()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'text/event-stream; charset=utf-8')
        self.assertEqual(response['Cache-Control'], 'no-cache')
        events = self._events(response)
        self.assertEqual(events[0], ('sources', {'sources': [{'document_id': doc_id, 'title': '背景文件'}]}))
        self.assertEqual(''.join(data['text'] for name, data in events if name == 'delta'), '這是串流的回答')
        self.assertEqual(events[-1], ('done', {}))

    def test_no_documents_streams_not_found_message(self):
        self._use(StreamingLLM)
        events = self._events(self._ask_stream())
        self.assertEqual(events[0], ('sources', {'sources': []}))
        self.assertIn('找不到', events[1][1]['text'])
        self.assertEqual(events[-1], ('done', {}))

    def test_failure_before_streaming_returns_503(self):
        self._use(FakeLLMService)
        self._upload()
        self._use(EmbedUnavailableLLMService)
        with self.assertLogs('documents.views', level='ERROR'):
            response = self._ask_stream()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data['code'], 'llm_unavailable')

    def test_generate_failure_before_first_text_returns_503(self):
        self._use(FailsBeforeStreamLLM)
        self._upload()
        with self.assertLogs('documents.views', level='ERROR'):
            response = self._ask_stream()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn('AIzaFAKEKEY123', json.dumps(response.data))

    def test_failure_mid_stream_sends_error_event_without_leaking(self):
        self._use(BreaksMidStreamLLM)
        self._upload()
        with self.assertLogs('documents.views', level='ERROR'):
            response = self._ask_stream()
            body = b''.join(response.streaming_content).decode()
        events = parse_sse(body)
        self.assertEqual(events[1], ('delta', {'text': '前半段'}))
        self.assertEqual(events[-1][0], 'error')
        self.assertEqual(events[-1][1]['code'], 'llm_unavailable')
        self.assertNotIn('AIzaFAKEKEY123', body)

    def test_requires_login(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self._ask_stream().status_code, status.HTTP_401_UNAUTHORIZED)

    def test_blank_question_rejected(self):
        self.assertEqual(self._ask_stream('').status_code, status.HTTP_400_BAD_REQUEST)

    def test_shares_rate_limit_with_ask(self):
        self._use(StreamingLLM)
        with patch('documents.views.AskRateThrottle.THROTTLE_RATES', {'ask': '1/min'}):
            self.client.post(reverse('document-ask'), {'question': '問題'})
            response = self._ask_stream()
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_other_users_documents_never_streamed(self):
        self._use(StreamingLLM)
        self._upload()
        other = User.objects.create_user(username='stream_other', password='testpass123')
        self.client.force_authenticate(user=other)
        self.assertEqual(self._events(self._ask_stream())[0], ('sources', {'sources': []}))


class FakeStreamModels:
    """假的 client.models：generate_content_stream 依劇本回傳一串片段，或在某個位置丟出錯誤。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def generate_content_stream(self, model, contents, config=None):
        self.calls += 1
        plan = self.script.pop(0)
        if isinstance(plan, Exception):
            raise plan

        def chunks():
            for item in plan:
                if isinstance(item, Exception):
                    raise item
                yield SimpleNamespace(text=item, usage_metadata=None)
        return chunks()


def server_error():
    return errors.ServerError(503, {'error': {'code': 503, 'status': 'UNAVAILABLE', 'message': 'overloaded'}})


class GenerateStreamServiceTests(SimpleTestCase):

    def _service(self, script):
        models = FakeStreamModels(script)
        return LLMService(client=SimpleNamespace(models=models), sleep=lambda s: None), models

    def test_yields_text_pieces(self):
        service, _ = self._service([['公司', '在台北']])
        self.assertEqual(list(service.generate_stream('prompt')), ['公司', '在台北'])

    def test_transient_error_before_first_piece_is_retried(self):
        service, models = self._service([server_error(), ['好了']])
        with self.assertLogs('documents.llm_service', level='INFO'):
            self.assertEqual(list(service.generate_stream('prompt')), ['好了'])
        self.assertEqual(models.calls, 2)

    def test_error_mid_stream_becomes_llm_unavailable(self):
        service, _ = self._service([['前半', httpx.ReadError('connection reset')]])
        stream = service.generate_stream('prompt')
        self.assertEqual(next(stream), '前半')
        with self.assertLogs('documents.llm_service', level='WARNING'):
            with self.assertRaises(LLMUnavailableError):
                next(stream)

    def test_empty_pieces_are_skipped(self):
        service, _ = self._service([['', '有字', None]])
        self.assertEqual(list(service.generate_stream('prompt')), ['有字'])

    def test_fake_backend_streams_demo_answer(self):
        from django.test import override_settings
        with override_settings(LLM_BACKEND='fake'):
            pieces = list(LLMService().generate_stream('文件內容：\n公司位於台北市。\n\n問題：在哪？'))
        self.assertGreater(len(pieces), 1)
        self.assertIn('公司位於台北市', ''.join(pieces))
