import logging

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
from .llm_service import LLMService, LLMUnavailableError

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

class DocumentAskView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [AskRateThrottle]

    @extend_schema(
        summary='針對自己的文件提問',
        request=DocumentAskSerializer,
        responses={
            200: AskAnswerSerializer,
            429: OpenApiResponse(description='提問太頻繁，請稍後再試（回應標頭 Retry-After 為等待秒數）'),
            503: OpenApiResponse(ErrorSerializer, description='AI 服務暫時無法使用'),
        },
    )
    def post(self, request):
        serializer = DocumentAskSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        question = serializer.validated_data['question']

        try:
            return Response(self._answer(question, request.user.id))
        except LLMUnavailableError:
            # 細節（含原始 Gemini 錯誤）只寫進 log；只記 user_id，不記問題內容
            logger.exception('ask failed: llm unavailable, user_id=%s', request.user.id)
            return Response(
                {'code': 'llm_unavailable', 'detail': 'AI 服務暫時無法使用，請稍後再試。'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

    def _answer(self, question, user_id):
        """正常的問答流程：向量化問題 → 查 Chroma → 生成回答。"""
        llm = LLMService()
        collection = get_chroma_collection()

        query_embedding = llm.embed(question)
        results = collection.query(
            query_embeddings=[query_embedding],
            n_results=3,
            where={'user_id': user_id}
        )

        retrieved_chunks = results['documents'][0]
        metadatas = results['metadatas'][0]

        if not retrieved_chunks:
            return {
                'answer': '目前找不到相關的文件內容，請確認是否已上傳相關文件。',
                'sources': []
            }

        context = '\n\n'.join(retrieved_chunks)
        prompt = f"""你是一個嚴謹的文件問答助理。請「只根據」以下提供的文件內容回答問題，絕對不要加入文件內容沒有提到的資訊，也不要根據你自己的知識、常識或推測做任何補充或延伸建議。

如果文件內容不足以回答問題，請直接回覆「文件中沒有提到相關資訊」，不要嘗試自行推論、舉例或給出一般性建議。

文件內容：
{context}

問題：{question}"""

        answer = llm.generate(prompt)

        sources = []
        seen_ids = set()
        for meta in metadatas:
            if meta['document_id'] not in seen_ids:
                sources.append({'document_id': meta['document_id'], 'title': meta['title']})
                seen_ids.add(meta['document_id'])

        return {
            'answer': answer,
            'sources': sources
        }
