FROM python:3.13-slim
WORKDIR /app
COPY worker.py direct.py transport.py .
USER 10001:10001
CMD ["python", "-Bu", "worker.py"]
