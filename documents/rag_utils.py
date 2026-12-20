import logging
import os
import uuid

from django.conf import settings

from .llm_service import LLMService, LLMUnavailableError
from .models import Document

logger = logging.getLogger(__name__)


def chunk_text(text, chunk_size=500, overlap=50):
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end]
        chunks.append(chunk)
        start += chunk_size - overlap
    return chunks


SUPPORTED_EXTENSIONS = ('.txt', '.pdf', '.docx')


def file_extension(file_name):
    """取出小寫的副檔名，例如 'NOTES.TXT' → '.txt'；沒有副檔名時回傳 ''。"""
    return os.path.splitext(file_name)[1].lower()


def extract_text_from_file(file_path):
    extension = file_extension(file_path)
    if extension == '.txt':
        with open(file_path, 'r', encoding='utf-8') as f:
            return f.read()
    elif extension == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(file_path)
        text = ''
        for page in reader.pages:
            text += page.extract_text() or ''
        return text
    elif extension == '.docx':
        from docx import Document as DocxDocument
        doc = DocxDocument(file_path)
        text = '\n'.join([para.text for para in doc.paragraphs])
        return text
    else:
        raise ValueError(f"不支援的檔案格式: {file_path}")


_chroma_client = None


def get_chroma_client():
    """取得共用的 Chroma 倉庫；第一次用到才建立。

    - 有設定 CHROMA_HOST：連到 Chroma server（Docker 裡 web 和 worker 共用同一個，可以同時讀寫）
    - 沒有設定：存在本機資料夾 CHROMA_PATH（本機開發用，只適合單一 process）
    """
    global _chroma_client
    if _chroma_client is None:
        import chromadb
        if settings.CHROMA_HOST:
            _chroma_client = chromadb.HttpClient(host=settings.CHROMA_HOST, port=settings.CHROMA_PORT)
        else:
            _chroma_client = chromadb.PersistentClient(path=settings.CHROMA_PATH)
    return _chroma_client


def set_chroma_client(client):
    """替換 Chroma 倉庫，讓測試可以改用記憶體模式。"""
    global _chroma_client
    _chroma_client = client


def get_chroma_collection():
    return get_chroma_client().get_or_create_collection(name=settings.CHROMA_COLLECTION)


def delete_document_chunks(document_id):
    """刪除某份文件在 Chroma 裡的全部 chunk；沒有 chunk 時什麼都不做。"""
    get_chroma_collection().delete(where={'document_id': document_id})


def process_document(document, llm=None, allow_retry=False):
    """處理一份文件：pending → 清舊 chunk → 建立 chunk → ready；失敗時清掉殘留並改成 failed。

    上傳和重新處理（T5）都走這個流程（現在由背景工作 documents.tasks 呼叫）。
    任何錯誤都會被接住並寫進 log，不會往外丟。

    allow_retry=True 時，如果失敗原因是 AI 服務暫時不能用（LLMUnavailableError），
    文件會維持 pending（不是 failed），由呼叫端（背景工作）決定晚一點再試。
    """
    mark_pending(document)
    try:
        _index_chunks(document, llm)
        new_status = Document.Status.READY
    except LLMUnavailableError:
        delete_document_chunks(document.id)  # 清掉處理到一半寫進去的 chunk
        if allow_retry:
            logger.warning('document processing will retry: document_id=%s', document.id)
            new_status = Document.Status.PENDING
        else:
            logger.exception('document processing failed: document_id=%s', document.id)
            new_status = Document.Status.FAILED
    except Exception:
        # log 只記 document_id，不記文件內容
        logger.exception('document processing failed: document_id=%s', document.id)
        delete_document_chunks(document.id)  # 清掉處理到一半寫進去的 chunk
        new_status = Document.Status.FAILED

    # 用 update 而不是 save：如果使用者在處理途中刪掉了文件，update 會回傳 0，不會把文件「救回來」
    updated = Document.objects.filter(id=document.id).update(status=new_status)
    if not updated:
        delete_document_chunks(document.id)  # 文件已經不在了：剛剛寫進去的 chunk 也要清掉
        logger.info('document deleted while processing: document_id=%s', document.id)
    document.status = new_status
    return document


def mark_pending(document):
    """把文件改成 pending 並清掉舊 chunk（不變條件 1：只有 ready 文件才有 chunk）。"""
    document.status = Document.Status.PENDING
    document.save(update_fields=['status'])
    delete_document_chunks(document.id)


def _index_chunks(document, llm=None):
    """讀檔 → 切段 → 向量化 → 寫入 Chroma（內部步驟，失敗會直接丟出錯誤）。"""
    llm = llm or LLMService()
    collection = get_chroma_collection()

    text = extract_text_from_file(document.file.path)
    chunks = chunk_text(text)

    for i, chunk in enumerate(chunks):
        embedding = llm.embed(chunk)
        unique_id = f"doc{document.id}_chunk{i}_{uuid.uuid4().hex[:8]}"
        collection.add(
            ids=[unique_id],
            embeddings=[embedding],
            documents=[chunk],
            metadatas=[{
                'user_id': document.user.id,
                'document_id': document.id,
                'title': document.title,
            }]
        )
