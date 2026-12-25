FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/root/.cache/huggingface \
    FASTEMBED_CACHE_PATH=/root/.cache/huggingface/fastembed \
    TOKENIZERS_PARALLELISM=false

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libgomp1 \
    libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN pip install --upgrade pip

COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

# Pre-cache tiktoken cl100k_base BPE vocabulary for deterministic offline chunking.
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY config.py app.py /app/

RUN mkdir -p /app/data/live_docs /root/.cache/huggingface/fastembed

EXPOSE 8765

CMD ["python", "app.py"]
