FROM python:3.12-slim

WORKDIR /app

COPY pilot/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY api/config.py /app/api/config.py
COPY api/workers/__init__.py /app/api/workers/__init__.py
COPY api/workers/genomic_worker.py /app/api/workers/genomic_worker.py
COPY api/services/sample_qc.py /app/api/services/sample_qc.py
COPY pilot/ /app/pilot/

ENV PYTHONPATH=/app/api:/app

RUN useradd --system --no-create-home --uid 10001 pilot
USER pilot

EXPOSE 10000
CMD ["sh", "-c", "uvicorn pilot.app:app --host 0.0.0.0 --port ${PORT:-10000}"]
