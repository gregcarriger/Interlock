# The image for the sandbox: Python, an MCP client library and one script. No Interlock code, no key, no token.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt \
 && groupadd -g 1000 sandbox && useradd -u 1000 -g 1000 -d /sandbox -m sandbox
COPY agent.py /app/agent.py
# A harmless file that ordinary file permissions let the agent change. So if a change is refused, OpenShell refused it.
RUN mkdir /app/fixture && echo "synthetic fixture, unchanged" > /app/fixture/protected.txt \
 && chown -R 1000:1000 /app/fixture && chmod 666 /app/fixture/protected.txt
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 1000:1000
WORKDIR /sandbox
CMD ["sleep", "infinity"]
