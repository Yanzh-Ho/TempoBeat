# 成績 API。Nginx 直接用官方映像檔，不在這裡 build。
FROM python:3.13.18-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# 先裝套件：只改程式碼時不用重裝，在 Pi 上 build 才不會太慢
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

COPY api.py .

# access log 由 Nginx 記錄。執行的使用者由 docker-compose.yml 指定
CMD ["uvicorn", "--factory", "api:create_app_from_env", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
