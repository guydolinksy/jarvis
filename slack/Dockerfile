FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir slack-sdk==3.39.0 httpx==0.28.1 cryptography==46.0.5
COPY connector.py .
USER 10001:10001
ENTRYPOINT ["python", "-B", "connector.py"]
