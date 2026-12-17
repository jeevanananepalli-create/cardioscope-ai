# CardioScope AI API image for Azure.
#
# Same as the root Dockerfile, but the trained models are baked in, because Azure
# Container Apps has no host folder to mount them from. deploy.ps1 builds it from a
# staged copy of the repository that includes ml/models (which .dockerignore excludes).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# libgomp is needed by XGBoost and scikit-learn at runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY apps/api/requirements.txt apps/api/requirements.txt
# Pin the versions the models were trained with: a pickled scikit-learn model may not load in another version.
COPY requirements-lock.txt ./
COPY ml/__init__.py ml/__init__.py
COPY ml/src ml/src
COPY ml/configs ml/configs
RUN pip install . -r apps/api/requirements.txt -c requirements-lock.txt

COPY apps/__init__.py apps/__init__.py
COPY apps/api apps/api
COPY ml/reports/metrics/class_distribution.json ml/reports/metrics/class_distribution.json
COPY ml/models ml/models

# uid 1000 matches the Azure Files mount options in deploy.ps1.
RUN useradd --create-home --uid 1000 appuser
USER appuser

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "apps.api.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
