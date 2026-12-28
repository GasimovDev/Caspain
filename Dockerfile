# Khudaferin - Caspian Sea pollution backend
# One image for both programs: the API (the default command below) and the worker,
# which is started with "python -m src.worker". See docs/deploy-railway.md.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# The slim image lacks this library, which rasterio needs to read images.
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# --- Layer 1: dependencies (cached unless requirements change) --------------
COPY KazakhAI_ML_Gemini/requirements-server.txt ./requirements-server.txt
RUN pip install --upgrade pip && pip install -r requirements-server.txt

# --- Layer 2: application code -----------------------------------------------
COPY KazakhAI_ML_Gemini/api ./api
COPY KazakhAI_ML_Gemini/src ./src
COPY KazakhAI_ML_Gemini/run.py ./run.py

# Stops the build, instead of the deployment, if something is missing.
RUN python -c "import api.app, src.worker"

EXPOSE 8000

CMD ["python", "run.py"]
