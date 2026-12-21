FROM python:3.13-slim AS dependencies
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY gs/requirements.txt .
COPY common/pyproject.toml /tmp/common/
COPY common/src /tmp/common/src
RUN pip install --no-cache-dir -r requirements.txt /tmp/common && rm -rf /tmp/common

FROM dependencies AS development
RUN pip install --no-cache-dir 'watchfiles>=1,<2'
COPY gs/dev_reload.py /app/dev_reload.py
ENV PYTHONPATH=/app/common/src WATCHFILES_FORCE_POLLING=true
USER 10001:10001
ENTRYPOINT ["python", "/app/dev_reload.py"]
CMD ["python", "-m", "gs.loop"]

FROM dependencies AS production
COPY gs/gs.py gs/group_sync.py gs/
USER 10001:10001
CMD ["python", "-m", "gs.gs"]
