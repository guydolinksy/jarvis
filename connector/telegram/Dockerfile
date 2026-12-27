FROM python:3.12-slim
WORKDIR /app
COPY connector/telegram/requirements.txt .
COPY common/ /tmp/common/
RUN pip install --no-cache-dir -r requirements.txt /tmp/common
COPY connector/telegram/connector.py connector/telegram/bot.py connector/telegram/runtime.py ./
COPY connector/telegram/skills/ ./skills/
EXPOSE 8000 8091
USER 10001:10001
CMD ["python", "-B", "connector.py"]
