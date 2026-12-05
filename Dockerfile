# Reproducible image: base pinned by digest, every Python dependency pinned by version AND hash.
FROM python:3.11.9-slim-bookworm@sha256:8fb099199b9f2d70342674bd9dbccd3ed03a258f26bbd1d556822c6dfc60c317

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/matplotlib

WORKDIR /app

# dependency layer first (cached unless the lockfile changes); --require-hashes rejects any
# artefact whose hash is not in the lockfile, --no-deps forbids resolving anything unlisted
COPY requirements.lock .
RUN pip install --require-hashes --no-deps -r requirements.lock

COPY pyproject.toml README.md SUBMISSION.md Dockerfile ./
COPY configs ./configs
COPY src ./src
COPY tests ./tests

RUN useradd --create-home --uid 10001 mm \
    && mkdir -p /app/out \
    && chmod -R a+rX /app \
    && chmod a+rwx /app/out /app
USER mm

ENTRYPOINT ["python", "-m", "mm"]
# default = the one-command evaluation: in-sample + out-of-sample suites (< 3 min end to end)
CMD ["run", "--config", "configs/default.yaml", "configs/oos.yaml", "--seeds", "3", "--horizon", "240", "--out", "out"]
