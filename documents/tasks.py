"""背景工作（Django 6 內建的 Tasks 框架）。

比喻：上傳 API 是「櫃台」，只負責收件、發號碼牌（status=pending）；
真正切段、向量化的是「後場」worker，做完再把狀態改成 ready 或 failed。
這樣上傳大檔案時，使用者不用一直等。

要用哪一種 worker 由 settings.TASKS 決定：
- immediate（預設）：收件後馬上在同一個請求裡處理，跟以前一樣，本機開發和測試最簡單
- database：工作存進資料庫，由另一個 process（python manage.py db_worker）處理，Docker 用這個
"""
import logging
from datetime import timedelta

from django.tasks import default_task_backend, task
from django.utils import timezone

from .models import Document
from .rag_utils import mark_pending, process_document

logger = logging.getLogger(__name__)

# 自動重試：AI 服務暫時不能用時（LLM Service 自己的 1、2、4 秒重試也用完了），
# 隔 30 秒、再隔 120 秒各試一次，總共最多 3 次；第 3 次還失敗才標記 failed
MAX_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = [30, 120]


@task
def process_document_task(document_id, attempt=1):
    """後場：處理一份文件。參數只放 id 和第幾次嘗試（要能存成 JSON），文件內容由 worker 自己讀。"""
    try:
        document = Document.objects.get(id=document_id)
    except Document.DoesNotExist:
        logger.info('document deleted before processing: document_id=%s', document_id)
        return

    # immediate 模式沒辦法「晚一點再做」（supports_defer=False），就不重試
    can_retry = attempt < MAX_ATTEMPTS and default_task_backend.supports_defer
    process_document(document, allow_retry=can_retry)

    if can_retry and document.status == Document.Status.PENDING:
        delay = RETRY_DELAYS_SECONDS[attempt - 1]
        process_document_task.using(run_after=timezone.now() + timedelta(seconds=delay)) \
            .enqueue(document_id, attempt + 1)
        logger.warning('document retry scheduled: document_id=%s attempt=%s delay=%ss',
                       document_id, attempt + 1, delay)


def enqueue_processing(document):
    """櫃台：先把文件改成 pending、清掉舊 chunk，再把工作排進佇列。"""
    mark_pending(document)
    process_document_task.enqueue(document.id)
    document.refresh_from_db()   # immediate 模式下工作已經做完，要讀回最新狀態
    return document
