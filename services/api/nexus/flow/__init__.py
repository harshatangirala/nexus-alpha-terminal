"""AI Workflow Studio: drag-and-drop research pipelines (data -> features -> labels -> models -> signals -> backtests).

The gateway side (``service.py``) stores workflows, serves the node catalog and the data dashboard, and runs graphs
in a separate worker process (``worker.py``) so CPU-heavy training never blocks the event loop (ADR-007) and the heavy
libraries (PyTorch, LightGBM, transformers) stay out of the gateway's environment.

Nothing in this package can reach a broker: it imports nothing from ``nexus.dhan`` (a test enforces it). Data comes
from local caches written by the read-only gateway (daily/5-minute history, the long export, stored news) and from a
snapshot of the live board the gateway writes before a run. Every result is research on historical or paper data.
"""
