"""LLM Service：所有 LLM 呼叫的唯一入口（總機）。

除了這個模組，其他地方都不能直接 import Gemini SDK。
對外只提供兩個能力：
- embed：文字轉成向量
- generate：根據 prompt 產生回答
"""
import logging
import os
import time

import httpx                      # SDK 底層的網路套件；逾時、連不上時會丟出它的例外
from google.genai import errors   # 不變條件允許 Service 自己 import SDK

logger = logging.getLogger(__name__)     # 名字是 'documents.llm_service'


class LLMUnavailableError(Exception):
    """LLM 服務暫時無法使用。

    呼叫端（上傳處理、問答 API）只需要接這個例外，
    不需要知道背後是 Gemini 還是其他服務。
    """


def _is_daily_quota(exc):
    """429 的 quotaId 含 PerDay 或 Daily → 今天的額度用完了，重試也沒用。"""
    body = exc.details if isinstance(exc.details, dict) else {}   # 不是 dict 就當成空的
    error = body.get('error', body)              # 正常情況外面包一層 'error'；沒有就用自己
    for detail in error.get('details', []):      # details 是一個 list，逐一檢查
        for violation in detail.get('violations', []):
            quota_id = violation.get('quotaId', '')
            if 'PerDay' in quota_id or 'Daily' in quota_id:
                return True
    return False                                 # 找不到 → 不是每日額度


def _token_count(result):
    """從回應拿 token 用量；任何一層沒有就回傳 None（embed 的回應通常沒有）。"""
    usage = getattr(result, 'usage_metadata', None)
    return getattr(usage, 'total_token_count', None)


class LLMService:
    EMBED_MODEL = 'gemini-embedding-001'
    GENERATE_MODEL = 'gemini-3.6-flash'
    MAX_RETRIES = 3    # 最多重試 3 次（加上第 1 次，總共最多 4 次）
    BASE_DELAY = 1     # 第一次重試前等 1 秒，之後每次乘以 2

    def __init__(self, api_key=None, client=None, sleep=time.sleep):
        self._api_key = api_key
        self._client = client   # 測試可以直接塞假的 client；正式環境是 None，第一次用到才建立
        self._sleep = sleep     # 等待用的函式；正式環境是真的 time.sleep，測試換成 FakeSleep

    def _get_client(self):
        # 延遲初始化：第一次真的要呼叫時才讀 .env、才連線
        if self._client is None:
            self._client = self._create_client()
        return self._client

    def _create_client(self):
        """依 settings.LLM_BACKEND 決定要接哪一種 client。"""
        from django.conf import settings
        backend = getattr(settings, 'LLM_BACKEND', 'gemini')
        if backend == 'fake':
            # 展示模式：不需要 API key、不打網路；重試和 log 照常運作
            from .fake_gemini import FakeGeminiClient
            return FakeGeminiClient()
        if backend != 'gemini':
            raise ValueError(f"LLM_BACKEND 只能是 'gemini' 或 'fake'，目前是 {backend!r}")
        from dotenv import load_dotenv
        from google import genai

        load_dotenv()
        api_key = self._api_key or os.environ.get('GEMINI_API_KEY')
        if not api_key:
            # 設定問題不是暫時性錯誤，不用重試；但對外一樣只說「AI 服務暫時無法使用」
            logger.warning('GEMINI_API_KEY 未設定：請在 .env 填入 key，或用 LLM_BACKEND=fake 啟動展示模式')
            raise LLMUnavailableError('LLM 服務暫時無法使用')
        return genai.Client(api_key=api_key)

    def _call_with_retry(self, operation, model, func):
        attempt = 0                                  # 已經重試幾次
        start = time.monotonic()                     # 開始計時（碼錶，不受電腦校時影響）
        while True:
            try:
                result = func()                      # 先存起來，成功後寫完 log 再回傳
            except (errors.APIError, httpx.TransportError) as exc:   # Gemini 有回覆的錯誤 + 所有網路錯誤
                if not self._is_transient(exc) or attempt >= self.MAX_RETRIES:
                    self._log_call(operation, model, start, success=False,   # 放棄前先記一筆
                                   retries=attempt)
                    raise LLMUnavailableError(       # 不值得重試，或重試次數用完 → 放棄
                        'LLM 服務暫時無法使用'        # 不帶內部細節
                    ) from exc                       # 例外鏈：保留原始錯誤給開發者查
                self._sleep(self.BASE_DELAY * 2 ** attempt)   # 等 1、2、4 秒
                attempt += 1
                continue                             # 回到迴圈開頭，再試一次
            self._log_call(operation, model, start, success=True,
                           retries=attempt, tokens=_token_count(result))
            return result

    @staticmethod
    def _log_call(operation, model, start, success, retries, tokens=None):
        """寫一筆結構化 log；只放這 6 個欄位，絕不放 prompt 或文件內容。"""
        fields = {
            'operation': operation,
            'model': model,
            'duration_ms': round((time.monotonic() - start) * 1000),
            'success': success,
            'retries': retries,
            'tokens': tokens,
        }
        level = logging.INFO if success else logging.WARNING   # 失敗用 WARNING，比較顯眼
        logger.log(
            level,
            'llm_call operation=%(operation)s model=%(model)s duration_ms=%(duration_ms)s '
            'success=%(success)s retries=%(retries)s tokens=%(tokens)s',
            fields,                          # 給人看的訊息：%(欄位名)s 會自動從這個 dict 取值
            extra={'llm': fields},           # 給程式讀的：同一包欄位掛在 log 紀錄上
        )

    @staticmethod
    def _is_transient(exc):
        """判斷表：這個錯誤是暫時性的嗎？（值得重試嗎？）"""
        if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError)):   # 網路沒回應：逾時或連不上
            return True
        if isinstance(exc, httpx.TransportError):    # 其他網路錯誤（例如讀到一半斷線）：不重試
            return False
        if isinstance(exc, errors.ServerError):      # 5xx：對方的問題，等一下可能就好
            return True
        return exc.code == 429 and not _is_daily_quota(exc)   # 429 要重試，但每日額度用完不重試

    def embed(self, text: str) -> list[float]:
        result = self._call_with_retry(
            'embed', self.EMBED_MODEL,
            lambda: self._get_client().models.embed_content(
                model=self.EMBED_MODEL,
                contents=text,
            )
        )
        return list(result.embeddings[0].values)

    def generate(self, prompt: str) -> str:
        response = self._call_with_retry(
            'generate', self.GENERATE_MODEL,
            lambda: self._get_client().models.generate_content(
                model=self.GENERATE_MODEL,
                contents=prompt,
            )
        )
        return response.text

    def generate_stream(self, prompt: str):
        """串流版的 generate：一段一段 yield 回答文字（generator，產生器）。

        - 還沒拿到第一段之前出錯：跟 generate 一樣分類、重試，最後丟 LLMUnavailableError
        - 已經送出一部分之後才出錯：不能重來（前面的字已經給使用者了），直接丟 LLMUnavailableError
        """
        def open_stream():
            iterator = iter(self._get_client().models.generate_content_stream(
                model=self.GENERATE_MODEL,
                contents=prompt,
            ))
            return next(iterator, None), iterator   # 先拿第一段：大部分錯誤會在這裡出現，還可以重試

        start = time.monotonic()
        first, iterator = self._call_with_retry('generate_stream', self.GENERATE_MODEL, open_stream)
        if first is not None and first.text:
            yield first.text
        try:
            for chunk in iterator:
                if chunk.text:
                    yield chunk.text
        except (errors.APIError, httpx.TransportError) as exc:
            self._log_call('generate_stream', self.GENERATE_MODEL, start, success=False, retries=0)
            raise LLMUnavailableError('LLM 服務暫時無法使用') from exc
