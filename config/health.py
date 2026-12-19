"""健康檢查 /healthz：給 Docker、監控工具用，不需要登入。

只回答「活著嗎、資料庫連得上嗎」，錯誤細節只寫進 log，不放進回應。
"""
import logging

from django.db import connection
from django.http import JsonResponse

logger = logging.getLogger(__name__)


def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except Exception:
        logger.exception('health check failed: database')
        return JsonResponse({'status': 'error', 'database': 'error'}, status=503)
    return JsonResponse({'status': 'ok', 'database': 'ok'})
