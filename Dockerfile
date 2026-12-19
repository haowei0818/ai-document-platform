# AI 文件管理平台的映像檔（image）：Python 3.13 + gunicorn
FROM python:3.13-slim

# 不產生 .pyc、log 直接輸出（docker logs 才看得到）
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 先只複製 requirements.txt 再安裝：程式碼改了但套件沒變時，這一層可以用快取，不用重裝
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# 把 CSS/JS 集中到 staticfiles/，由 whitenoise 提供
RUN DJANGO_SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput

# 不用 root 執行，比較安全；/data 放上傳的檔案和向量資料庫
RUN useradd --create-home app && mkdir -p /data/media /data/chroma && chown -R app /app /data
USER app

EXPOSE 8000

# 先套用資料庫遷移，再啟動 gunicorn（2 個 process × 4 個執行緒）
# 向量資料庫在 docker compose 裡是獨立的 Chroma server，所以可以開多個 process
CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 120 --access-logfile -"]
