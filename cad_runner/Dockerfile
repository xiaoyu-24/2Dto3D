FROM python:3.11-slim-bookworm
WORKDIR /opt/cad-runner
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp TMPDIR=/tmp
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglu1-mesa libxrender1 libx11-6 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir cadquery==2.8.0
COPY . .
USER 65534:65534
EXPOSE 8020
CMD ["python", "server.py"]
