FROM hashicorp/terraform:1.9 AS tf

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY --from=tf /bin/terraform /usr/local/bin/terraform
COPY requirements.txt .
RUN pip install -r requirements.txt fastapi "uvicorn[standard]"
# Checkov (free, open source) in its own virtualenv so its dependencies never clash with the agents' packages.
RUN python -m venv /opt/checkov && /opt/checkov/bin/pip install checkov
COPY agents ./agents
COPY policies ./policies
COPY ui ./ui
ENV AGENTOPS_OUTPUT_DIR=/tmp/output \
    AGENTOPS_DEPLOY_ENABLED=false \
    GOOGLE_GENAI_USE_VERTEXAI=true \
    GOOGLE_CLOUD_LOCATION=global
RUN useradd -m app && chown -R app /app
USER app
CMD ["sh", "-c", "uvicorn ui.app:app --host 0.0.0.0 --port ${PORT:-8080}"]
