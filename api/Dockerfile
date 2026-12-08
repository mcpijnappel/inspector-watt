FROM docker.io/library/python:3.13-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src

FROM base AS test
RUN pip install ".[test]"
COPY tests ./tests
CMD ["pytest", "-q"]

FROM base AS runtime
RUN pip install .
# what this image is (CI sets them: the release, or latest, and the commit); an exported recording says so
ARG APP_VERSION=dev
ARG APP_GIT=
ENV APP_VERSION=$APP_VERSION APP_GIT=$APP_GIT
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
