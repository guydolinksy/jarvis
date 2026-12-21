FROM python:3.13-slim
WORKDIR /app
COPY common/pyproject.toml ./common/
COPY common/src/ ./common/src/
RUN pip install --no-cache-dir httpx==0.28.1 "pymongo>=4.13,<5" ./common
COPY slack/connector.py .
USER 10001:10001
ENTRYPOINT ["python", "-B", "connector.py"]
