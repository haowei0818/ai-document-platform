"""AI 呼叫的時間上限：Gemini 一直不回應時要自動中斷，不能讓使用者等十幾分鐘。"""
import json
import socket
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from google import genai
from google.genai import errors
from rest_framework import status

from .llm_service import LLMService, LLMTimeoutError, LLMUnavailableError
from .test_background import BackgroundTestBase
from .tests import SECRET_ERROR_MESSAGE, FakeLLMService


class FakeClock:
    """假的碼錶：sleep 或 AI 呼叫花掉的時間由測試決定，不用真的等。"""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def server_error(code=503, name='UNAVAILABLE'):
    return errors.ServerError(code, {'error': {'code': code, 'status': name, 'message': 'x'}})


class SlowModels:
    """每次呼叫先花掉 seconds 秒，再演出 outcome；記下每次收到的逾時設定（毫秒）。"""

    def __init__(self, clock, script):
        self.clock, self.script, self.timeouts = clock, list(script), []

    def generate_content(self, model, contents, config=None):
        return self._next(config)

    def embed_content(self, model, contents, config=None):
        return self._next(config)

    def generate_content_stream(self, model, contents, config=None):
        pieces = self._next(config)

        def chunks():
            for seconds, text in pieces:
                self.clock.now += seconds
                yield SimpleNamespace(text=text, usage_metadata=None)
        return chunks()

    def _next(self, config):
        self.timeouts.append(config['http_options']['timeout'])
        seconds, outcome = self.script.pop(0)
        self.clock.now += seconds
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


ANSWER = SimpleNamespace(text='答案', usage_metadata=None)


class TimeBudgetTests(SimpleTestCase):

    def _service(self, script, timeout=60):
        clock = FakeClock()
        models = SlowModels(clock, script)
        llm = LLMService(client=SimpleNamespace(models=models), sleep=clock.sleep, clock=clock, timeout=timeout)
        return llm, models, clock

    def _raises(self, exception, func):
        with self.assertLogs('documents.llm_service', level='WARNING'), self.assertRaises(exception) as ctx:
            func()
        return ctx.exception

    def test_timeout_is_sent_with_every_kind_of_call(self):
        vector = SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1])])
        llm, models, _ = self._service([(0, vector), (0, ANSWER), (0, [(0, '答')])])
        llm.embed('文字')
        llm.generate('prompt')
        list(llm.generate_stream('prompt'))
        self.assertEqual(models.timeouts, [60000, 60000, 60000])

    @override_settings(LLM_TIMEOUT_SECONDS=25)
    def test_default_comes_from_settings(self):
        llm, models, _ = self._service([(0, ANSWER)], timeout=None)
        llm.generate('prompt')
        self.assertEqual(models.timeouts, [25000])

    def test_retry_only_gets_the_remaining_time(self):
        llm, models, _ = self._service([(20, server_error()), (5, ANSWER)])
        self.assertEqual(llm.generate('prompt'), '答案')
        self.assertEqual(models.timeouts, [60000, 39000])      # 60 - 20（第一次）- 1（重試前等待）

    def test_no_retry_when_too_little_time_left(self):
        # 只剩 4 秒：再試也來不及（Gemini 不接受低於 10 秒的期限）→ 直接放棄，不超過總時間
        llm, models, clock = self._service([(55, server_error())])
        error = self._raises(LLMUnavailableError, lambda: llm.generate('prompt'))
        self.assertNotIsInstance(error, LLMTimeoutError)       # 失敗原因是 503，不是等太久
        self.assertEqual(len(models.timeouts), 1)
        self.assertLessEqual(clock.now, 60)

    def test_hanging_call_raises_timeout_error(self):
        llm, models, clock = self._service([(60, httpx.ReadTimeout('timed out'))])
        self._raises(LLMTimeoutError, lambda: llm.generate('prompt'))
        self.assertEqual((len(models.timeouts), clock.now), (1, 60))

    def test_server_side_deadline_is_also_a_timeout(self):
        llm, _, _ = self._service([(60, server_error(504, 'DEADLINE_EXCEEDED'))])
        self._raises(LLMTimeoutError, lambda: llm.generate('prompt'))

    def test_stream_that_drags_on_is_cut_off(self):
        # 每段間隔都不長，但加起來超過總時間
        llm, _, _ = self._service([(0, [(25, '一'), (25, '二'), (25, '三'), (25, '四')])])
        received = []

        def read():
            for piece in llm.generate_stream('prompt'):
                received.append(piece)
        self._raises(LLMTimeoutError, read)
        self.assertEqual(received, ['一', '二'])


class RealSdkTimeoutTests(SimpleTestCase):
    """用真的 Gemini SDK 連到一個「接了電話但不說話」的本機伺服器：確認逾時設定真的有效（不打外網）。"""

    def setUp(self):
        self.server = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(self.server.close)
        self.connections = []
        threading.Thread(target=self._accept_and_stay_silent, daemon=True).start()
        port = self.server.getsockname()[1]
        client = genai.Client(api_key='test', http_options={'base_url': f'http://127.0.0.1:{port}'})
        self.llm = LLMService(client=client, timeout=0.5)

    def _accept_and_stay_silent(self):
        while True:
            try:
                self.connections.append(self.server.accept()[0])
            except OSError:
                return

    def _assert_gives_up_quickly(self, func):
        start = time.monotonic()
        with self.assertLogs('documents.llm_service', level='WARNING'), self.assertRaises(LLMTimeoutError):
            func()
        self.assertLess(time.monotonic() - start, 5)

    def test_silent_server_is_cut_off(self):
        self._assert_gives_up_quickly(lambda: self.llm.generate('prompt'))
        self._assert_gives_up_quickly(lambda: list(self.llm.generate_stream('prompt')))
        self._assert_gives_up_quickly(lambda: self.llm.embed('文字'))
        for connection in self.connections:
            connection.close()


class TimesOutLLM(FakeLLMService):
    def generate(self, prompt):
        raise LLMTimeoutError(SECRET_ERROR_MESSAGE)

    def generate_stream(self, prompt):
        raise LLMTimeoutError(SECRET_ERROR_MESSAGE)
        yield  # pragma: no cover（讓它成為 generator）


class TimesOutMidStreamLLM(FakeLLMService):
    def generate_stream(self, prompt):
        yield '前半段'
        raise LLMTimeoutError(SECRET_ERROR_MESSAGE)


class TimeoutApiTests(BackgroundTestBase):

    def setUp(self):
        super().setUp()
        cache.clear()

    def _ask(self, llm_class, url_name):
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, llm_class)
            patcher.start()
            self.addCleanup(patcher.stop)
        self._upload()
        with self.assertLogs('documents.views', level='ERROR'):
            response = self.client.post(reverse(url_name), {'question': '問題'}, format='json')
            body = b''.join(response.streaming_content).decode() if response.streaming else json.dumps(
                response.data, ensure_ascii=False)
        self.assertNotIn('AIzaFAKEKEY123', body)
        return response, body

    def test_timeout_returns_503_with_clear_message(self):
        for url_name in ('document-ask', 'document-ask-stream'):
            with self.subTest(url_name):
                response, _ = self._ask(TimesOutLLM, url_name)
                self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
                self.assertEqual(response.data['code'], 'llm_timeout')
                self.assertIn('太久', response.data['detail'])

    def test_timeout_mid_stream_sends_error_event(self):
        _, body = self._ask(TimesOutMidStreamLLM, 'document-ask-stream')
        self.assertIn('前半段', body)
        self.assertIn('event: error', body)
        self.assertIn('llm_timeout', body)
