FROM python:3.13-slim
WORKDIR /app
COPY common/ ./common/
RUN pip install --no-cache-dir ./common
COPY connector/email/worker.py connector/email/imap_adapter.py connector/email/messages.py connector/email/transport.py connector/email/smtp_adapter.py ./
COPY connector/email/skills/ ./skills/
EXPOSE 8091
USER 10001:10001
CMD ["python", "-Bu", "worker.py"]
