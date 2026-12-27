FROM python:3.13-slim AS dependencies
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
COPY --from=common /pyproject.toml /tmp/common/
COPY --from=common /src /tmp/common/src
RUN pip install --no-cache-dir -r requirements.txt /tmp/common && rm -rf /tmp/common
EXPOSE 8000 8001 8002

FROM dependencies AS development
RUN pip install --no-cache-dir 'watchfiles>=1,<2'
COPY dev_reload.py /app/dev_reload.py
# Poll Docker Desktop bind mounts, including edits made by atomic file replacement.
ENV PYTHONPATH=/app/common-src WATCHFILES_FORCE_POLLING=true
USER 10001:10001
ENTRYPOINT ["python", "/app/dev_reload.py"]
CMD ["python", "-m", "jarvis", "api"]

FROM dependencies AS production
COPY --from=alfred_connector / /app/alfred_connector
COPY jarvis jarvis
USER 10001:10001
CMD ["python", "-m", "jarvis", "api"]
