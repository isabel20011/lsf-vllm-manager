# Supply an approved Python 3.8+ image compatible with the site's LSF client.
ARG BASE_IMAGE=python:3.11-slim
FROM ${BASE_IMAGE}
WORKDIR /app
COPY watch.py /app/watch.py
CMD ["python3", "-u", "/app/watch.py"]
