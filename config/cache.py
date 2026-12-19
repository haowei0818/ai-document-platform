"""把環境變數 DJANGO_CACHE 轉成 Django 的 CACHES 設定。

- 沒設定（預設）：每個 process 自己的記憶體（LocMemCache），本機開發和測試用
- database：存在資料庫的 django_cache 資料表，多個 gunicorn process、多個容器都看得到同一份
  （提問頻率限制、登入次數限制的計數才會準確）；不需要 Redis，維持零成本
"""


def cache_config(name):
    if not name:
        return {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    if name == 'database':
        return {'default': {
            'BACKEND': 'django.core.cache.backends.db.DatabaseCache',
            'LOCATION': 'django_cache',     # 要先執行 python manage.py createcachetable
        }}
    raise ValueError(f"DJANGO_CACHE 只能是空的或 'database'，目前是 {name!r}")
