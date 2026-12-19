"""背景工作（Django 6 內建的 Tasks 框架）。

比喻：上傳 API 是「櫃台」，只負責收件、發號碼牌（status=pending）；
真正切段、向量化的是「後場」worker，做完再把狀態改成 ready 或 failed。
這樣上傳大檔案時，使用者不用一直等。

要用哪一種 worker 由 settings.TASKS 決定：
- immediate（預設）：收件後馬上在同一個請求裡處理，跟以前一樣，本機開發和測試最簡單
- database：工作存進資料庫，由另一個 process（python manage.py db_worker）處理，Docker 用這個
"""
import logging

from django.tasks import task

from .models import Document
from .rag_utils import mark_pending, process_document

logger = logging.getLogger(__name__)


@task
def process_document_task(document_id):
    """後場：處理一份文件。參數只放 id（要能存成 JSON），文件內容由 worker 自己讀。"""
    try:
        document = Document.objects.get(id=document_id)
    except Document.DoesNotExist:
        logger.info('document deleted before processing: document_id=%s', document_id)
        return
    process_document(document)


def enqueue_processing(document):
    """櫃台：先把文件改成 pending、清掉舊 chunk，再把工作排進佇列。"""
    mark_pending(document)
    process_document_task.enqueue(document.id)
    document.refresh_from_db()   # immediate 模式下工作已經做完，要讀回最新狀態
    return document
