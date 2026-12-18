FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir httpx==0.28.1
COPY connector.py .
USER 10001:10001
ENTRYPOINT ["python", "-B", "connector.py"]
