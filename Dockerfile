FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml requirements.lock ./
COPY src ./src
RUN pip install --no-cache-dir -r requirements.lock && pip install --no-cache-dir --no-deps . \
    && useradd --uid 10001 --create-home worker && mkdir /data && chown worker:worker /data
USER 10001:10001
ENV AW_DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "automatic_work.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
