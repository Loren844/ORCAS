# À construire depuis la racine du dépôt : le simulateur dépend de la bibliothèque model/.
#   docker build -f simulator/Dockerfile -t orca-simulator .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY model ./model
COPY simulator/pyproject.toml simulator/README.md ./simulator/
COPY simulator/src ./simulator/src
RUN pip install ./model ./simulator

RUN useradd --system --uid 1000 orca
USER orca

EXPOSE 5020 8100
ENTRYPOINT ["orca-simulator"]
