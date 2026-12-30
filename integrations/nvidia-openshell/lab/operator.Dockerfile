# OpenShell's command line, for the operator. It never runs in the sandbox. The build folder holds the checked download.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
COPY openshell /usr/local/bin/openshell
RUN useradd -u 10001 -d /home/operator -m lab
USER 10001:10001
CMD ["sleep", "infinity"]
