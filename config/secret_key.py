"""決定 Django 的 SECRET_KEY。

SECRET_KEY 用來簽 session、密碼重設連結等；被別人知道就能偽造。
開發時（DEBUG 開著）沒設定沒關係，用下面這把公開的開發用 key；
正式環境（DEBUG 關掉）一定要自己設定，否則直接啟動失敗，避免默默用公開的 key。
"""
from django.core.exceptions import ImproperlyConfigured

DEV_SECRET_KEY = 'django-insecure-y)e^u%dk(o4fkhs%&)@apk9k1id&%okk#q9+f*qgeto-c7%iog'


def secret_key(value, debug):
    value = (value or '').strip()
    if value and value != DEV_SECRET_KEY:
        return value
    if debug:
        return DEV_SECRET_KEY
    raise ImproperlyConfigured(
        'DJANGO_DEBUG 關閉時一定要設定 DJANGO_SECRET_KEY（寫在 .env），'
        '可以用 python -c "import secrets; print(secrets.token_urlsafe(50))" 產生一把。'
    )
