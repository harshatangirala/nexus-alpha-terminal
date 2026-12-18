"""Canonical event envelope shared by the NEXUS Terminal recorder (writer) and research replay (reader).

Every recorded event carries: event_id, schema_version, instrument_id, provider, feed, source_ts (exchange/provider
time if the packet has one, else null - never invented), received_at (UTC wall clock at receipt), available_at
(when research may first use it; = received_at for live recording), sequence (recorder's monotonic counter per
process run), run_id, quality (bit flags), session, payload (JSON text) and payload_hash (SHA-256 of payload).
"""
from __future__ import annotations

SCHEMA_VERSION = 1
ENVELOPE_COLUMNS = ["event_id", "schema_version", "instrument_id", "provider", "feed", "source_ts", "received_at",
                    "available_at", "sequence", "run_id", "quality", "session", "payload", "payload_hash"]

# quality bit flags
Q_OK = 0
Q_NO_SOURCE_TS = 1          # packet carried no exchange/provider timestamp
Q_STALE = 2                 # older than the feed's staleness threshold when recorded
Q_CROSSED_BOOK = 4          # best bid >= best ask
Q_PARTIAL_BOOK = 8          # one side missing or fewer levels than subscribed
Q_GAP_BEFORE = 16           # reconnect / gap marker preceded this event
Q_MARKET_CLOSED = 32        # recorded outside the regular session
Q_DUPLICATE = 64            # identical payload_hash already seen for this instrument within the run

FEEDS = {"quote", "tick", "depth20", "depth200", "option_chain", "news", "company_info", "technical", "movers",
         "cas", "gap", "session"}
