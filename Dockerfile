FROM python:3.13.18-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd --uid 1000 app
USER app
EXPOSE 8443
# アクセスログにはログイン用の一時コードが URL ごと残るため、出さない
CMD ["uvicorn", "app.main:app_from_env", "--factory", "--host", "0.0.0.0", "--port", "8443", "--no-access-log", "--ssl-certfile", "/tls/cert.pem", "--ssl-keyfile", "/tls/key.pem"]
