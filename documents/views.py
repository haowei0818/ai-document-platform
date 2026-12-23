import json
import logging

from django.conf import settings
from django.http import StreamingHttpResponse

from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from .models import Document
from drf_spectacular.utils import OpenApiResponse, extend_schema
from .serializers import AskAnswerSerializer, DocumentAskSerializer, DocumentSerializer, ErrorSerializer
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import UserRateThrottle
from .rag_utils import get_chroma_collection, delete_document_chunks
from .tasks import enqueue_processing
from .hybrid import rerank
from .llm_service import LLMService, LLMTimeoutError, LLMUnavailableError
from .prompts import build_prompt
from .answer_format import cited_sources, label_extra, label_extra_stream

logger = logging.getLogger(__name__)


class DocumentPagination(PageNumberPagination):
    """文件列表分頁：預設一頁 20 筆，可以用 ?page_size= 調整，最多 100 筆。"""
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100


class AskRateThrottle(UserRateThrottle):
    """提問頻率限制：依使用者分開計算，次數設定在 settings 的 DEFAULT_THROTTLE_RATES['ask']。"""
    scope = 'ask'


class DocumentUploadView(generics.CreateAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated]

    def perform_create(self, serializer):
        instance = serializer.save(user=self.request.user)
        enqueue_processing(instance)          # 排進背景處理；回應裡的 status 可能是 pending


class DocumentListView(generics.ListAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = DocumentPagination

    def get_queryset(self):
        # 新上傳的排最前面；同一時間上傳的再用 id 排，順序才穩定
        return Document.objects.filter(user=self.request.user).order_by('-uploaded_at', '-id')


class DocumentDetailView(generics.RetrieveDestroyAPIView):
    """GET 查詢單一文件（介面用來追蹤處理狀態）、DELETE 刪除。"""
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Document.objects.filter(user=self.request.user)

    def perform_destroy(self, instance):
        delete_document_chunks(instance.id)   # 先刪向量：萬一失敗，文件還在但不會外洩
        instance.delete()                     # 再刪資料庫紀錄


class DocumentReprocessView(generics.GenericAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Document.objects.filter(user=self.request.user)   # 只找得到自己的文件

    def post(self, request, pk):
        document = self.get_object()          # 找不到（或不是自己的）→ 自動回 404
        enqueue_processing(document)          # 跟上傳走同一條流程（背景處理）
        return Response(self.get_serializer(document).data)

NOT_FOUND_ANSWER = '目前找不到相關的文件內容，請確認是否已上傳相關文件。'
LLM_UNAVAILABLE_BODY = {'code': 'llm_unavailable', 'detail': 'AI 服務暫時無法使用，請稍後再試。'}
LLM_TIMEOUT_BODY = {'code': 'llm_timeout', 'detail': 'AI 回答等太久，已自動中斷，請稍後再試一次。'}


def llm_error_body(exc):
    return LLM_TIMEOUT_BODY if isinstance(exc, LLMTimeoutError) else LLM_UNAVAILABLE_BODY


TOP_K = 8                 # 交給 AI 的段落數
HYBRID_CANDIDATES = 24    # 混合檢索時，向量先找幾段候選


def retrieve(question, user_id, llm):
    """向量化問題 → 在 Chroma 裡只查這位使用者的段落 → 回傳 (prompt, 檢索到的文件)；查不到時回傳 (None, [])。

    settings.RETRIEVAL_MODE='hybrid' 時，先多找一些候選段落，再用關鍵字重新排序（見 hybrid.py）。
    """
    hybrid = settings.RETRIEVAL_MODE == 'hybrid'
    query_embedding = llm.embed(question)
    results = get_chroma_collection().query(
        query_embeddings=[query_embedding],
        n_results=HYBRID_CANDIDATES if hybrid else TOP_K,
        where={'user_id': user_id}
    )
    retrieved_chunks = results['documents'][0]
    metadatas = results['metadatas'][0]
    if not retrieved_chunks:
        return None, []
    if hybrid:
        order = rerank(question, retrieved_chunks, TOP_K)
        retrieved_chunks = [retrieved_chunks[i] for i in order]
        metadatas = [metadatas[i] for i in order]

    prompt = build_prompt(question, [(meta['title'], text) for meta, text in zip(metadatas, retrieved_chunks)])

    sources = []
    seen_ids = set()
    for meta in metadatas:
        if meta['document_id'] not in seen_ids:
            sources.append({'document_id': meta['document_id'], 'title': meta['title']})
            seen_ids.add(meta['document_id'])
    return prompt, sources


class DocumentAskView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AskRateThrottle]

    @extend_schema(
        summary='針對自己的文件提問',
        request=DocumentAskSerializer,
        responses={
            200: AskAnswerSerializer,
            429: OpenApiResponse(description='提問太頻繁，請稍後再試（回應標頭 Retry-After 為等待秒數）'),
            503: OpenApiResponse(ErrorSerializer, description='AI 服務暫時無法使用（llm_unavailable）或回答等太久（llm_timeout）'),
        },
    )
    def post(self, request):
        serializer = DocumentAskSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.validated_data['question']

        try:
            llm = LLMService()
            prompt, sources = retrieve(question, request.user.id, llm)
            answer = label_extra(llm.generate(prompt)) if prompt else NOT_FOUND_ANSWER
        except LLMUnavailableError as exc:
            # 細節（含原始 Gemini 錯誤）只寫進 log；只記 user_id，不記問題內容
            logger.exception('ask failed: llm unavailable, user_id=%s', request.user.id)
            return Response(llm_error_body(exc), status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response({'answer': answer, 'sources': cited_sources(answer, sources)})


def sse_event(name, data):
    """組一個 SSE 事件。data 用 JSON，回答裡有換行也不會弄亂格式。"""
    return f'event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'


class DocumentAskStreamView(APIView):
    """串流版的提問：一段一段送回答，寫完才知道引用了哪些文件，所以接著送來源，最後送 done。"""
    permission_classes = [IsAuthenticated]
    throttle_classes = [AskRateThrottle]     # 和一般提問共用同一個次數限制

    @extend_schema(
        summary='針對自己的文件提問（串流回答，SSE）',
        description='回應是 text/event-stream，依序送出事件：'
                    '多個 `delta`（{"text": "..."}）→ `sources`（{"sources": [...]}，回答引用到的文件）→ `done`（{}）。'
                    '回答途中 AI 服務中斷時，最後一個事件是 `error`，不會有 `sources`（{"code": "llm_unavailable" 或 "llm_timeout", "detail": "..."}）。',
        request=DocumentAskSerializer,
        responses={
            (200, 'text/event-stream'): OpenApiResponse(description='SSE 事件串流'),
            429: OpenApiResponse(description='提問太頻繁，請稍後再試'),
            503: OpenApiResponse(ErrorSerializer, description='還沒開始回答就失敗：AI 服務暫時無法使用或等太久'),
        },
    )
    def post(self, request):
        serializer = DocumentAskSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.validated_data['question']
        user_id = request.user.id

        try:
            llm = LLMService()
            prompt, sources = retrieve(question, user_id, llm)
            if prompt:
                pieces = label_extra_stream(llm.generate_stream(prompt))
                first = next(pieces, None)     # 先拿到第一段：還沒開始回答就失敗的話，可以回 503
            else:
                pieces, first = iter(()), NOT_FOUND_ANSWER
        except LLMUnavailableError as exc:
            logger.exception('ask stream failed: llm unavailable, user_id=%s', user_id)
            return Response(llm_error_body(exc), status=status.HTTP_503_SERVICE_UNAVAILABLE)

        def events():
            sent = []
            if first:
                sent.append(first)
                yield sse_event('delta', {'text': first})
            try:
                for piece in pieces:
                    sent.append(piece)
                    yield sse_event('delta', {'text': piece})
            except LLMUnavailableError as exc:
                logger.exception('ask stream interrupted: llm unavailable, user_id=%s', user_id)
                yield sse_event('error', llm_error_body(exc))
                return
            yield sse_event('sources', {'sources': cited_sources(''.join(sent), sources)})
            yield sse_event('done', {})

        response = StreamingHttpResponse(events(), content_type='text/event-stream; charset=utf-8')
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'    # 叫前面的 proxy（例如 nginx）不要等整段收完才轉送
        return response
