# The guard and the approval service. Build: docker build --target interlock -t interlock:local .
# The digest is what runs, and the tag is for readers.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS interlock
WORKDIR /app
COPY pyproject.toml LICENSE ./
COPY docs/PYPI.md docs/
COPY interlock interlock
RUN pip install --no-cache-dir ".[mcp,telemetry]"
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 INTERLOCK_LISTEN=0.0.0.0
ENTRYPOINT ["python", "-m", "interlock.adapters.serve"]

# Adds the synthetic plant and the test client. Only for a local run.
FROM interlock AS demo
COPY examples examples
ENTRYPOINT ["python"]
