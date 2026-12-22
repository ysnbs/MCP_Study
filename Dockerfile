# Study Coach, hosted mode (Fly.io). No disk reading, no OCR: small image.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY requirements-hosted.txt .
RUN pip install --no-cache-dir -r requirements-hosted.txt

# Only the code the server needs.
COPY server.py .
COPY study_coach/ study_coach/

# Runs as root on purpose: Fly mounts the volume at /data owned by root,
# over whatever this image had there, so a non-root user could not write
# to it without an entrypoint that chowns /data and then drops privileges.
# The Machine is a Firecracker microVM, so root here stays inside that VM.
RUN mkdir -p /data

ENV STUDY_COACH_HOSTED=1 \
    STUDY_COACH_DATA=/data \
    PORT=8080

EXPOSE 8080
CMD ["python", "server.py"]
