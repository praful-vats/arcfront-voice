FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements-service.txt requirements.txt ./
RUN pip install --no-cache-dir -r requirements-service.txt
COPY arcfront_voice ./arcfront_voice
COPY examples/practices ./examples/practices
RUN useradd --create-home app && mkdir -p /data && chown app /data
USER app
ENV ARCFRONT_DATABASE_URL=sqlite:////data/arcfront.db
EXPOSE 8000
CMD ["uvicorn", "arcfront_voice.service.app:make_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
