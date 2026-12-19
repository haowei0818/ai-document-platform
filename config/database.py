"""把環境變數 DATABASE_URL 轉成 Django 的 DATABASES 設定。

DATABASE_URL 是業界常見的寫法，一個字串就包含所有連線資訊：

    postgres://帳號:密碼@主機:埠號/資料庫名稱

沒有設定時用專案資料夾裡的 SQLite，所以本機開發、跑測試都不需要另外裝資料庫。
"""
from urllib.parse import unquote, urlparse

POSTGRES_SCHEMES = ('postgres', 'postgresql')


def database_config(url, base_dir):
    if not url:
        return {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': base_dir / 'db.sqlite3',
        }

    parsed = urlparse(url)
    if parsed.scheme == 'sqlite':
        # sqlite:////data/app.sqlite3 → /data/app.sqlite3（絕對路徑，4 條斜線）
        # sqlite:///db.sqlite3        → db.sqlite3（相對路徑，3 條斜線）
        return {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': parsed.path[1:],
        }
    if parsed.scheme in POSTGRES_SCHEMES:
        return {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': parsed.path.lstrip('/'),
            'USER': unquote(parsed.username or ''),
            'PASSWORD': unquote(parsed.password or ''),   # 密碼裡的 @、/ 要寫成 %40、%2F
            'HOST': parsed.hostname or '',
            'PORT': str(parsed.port or ''),
        }
    raise ValueError(f'DATABASE_URL 只支援 sqlite 或 postgres，目前是 {parsed.scheme!r}')
