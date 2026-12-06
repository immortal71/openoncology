"""
One Celery app with every task registered, for a single worker process that
serves all queues (the laptop worker in deploy/laptop/).

The per-queue workers in docker-compose.yml each import only their own module.
A worker that consumes several queues needs every task registered at start-up,
or a message for an unimported task is rejected as unregistered.
"""
from workers import celery_app
from workers import ai_worker, custom_drug_worker, gdpr_worker, genomic_worker, notify_worker

__all__ = [
    "celery_app",
    "ai_worker",
    "custom_drug_worker",
    "gdpr_worker",
    "genomic_worker",
    "notify_worker",
]
