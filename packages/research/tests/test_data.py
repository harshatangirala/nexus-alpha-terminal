import hashlib
import json

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from nexus_research.data.pit import PITStore
from nexus_research.data.replay import gaps, load_events, stream_hash
from nexus_research.data.schema import ENVELOPE_COLUMNS


def facts(rows):
    return pd.DataFrame(rows, columns=["entity_id", "event_time", "available_at", "value"])


def test_as_of_uses_only_what_was_knowable(tmp_path):
    st = PITStore(tmp_path)
    st.write("eps", facts([("A", "2024-01-01", "2024-01-02", 1.0), ("B", "2024-01-01", "2024-01-03", 5.0)]))
    st.write("eps", facts([("A", "2024-01-01", "2024-01-10", 2.0)]))         # revision of the same period
    assert st.as_of("eps", "2024-01-05").set_index("entity_id")["value"].to_dict() == {"A": 1.0, "B": 5.0}
    assert st.as_of("eps", "2024-01-11").set_index("entity_id")["value"].to_dict() == {"A": 2.0, "B": 5.0}
    assert st.as_of("eps", "2024-01-02 12:00").set_index("entity_id")["value"].to_dict() == {"A": 1.0}


def test_future_data_mutation_cannot_change_a_past_snapshot(tmp_path):
    st = PITStore(tmp_path)
    st.write("px", facts([("A", "2024-03-01", "2024-03-01 16:00", 10.0), ("B", "2024-03-01", "2024-03-01 16:00", 20.0)]))
    t = "2024-03-05"
    before = st.as_of("px", t)
    st.write("px", facts([("A", "2024-03-06", "2024-03-06 16:00", 11.0),          # later bar
                          ("B", "2024-03-01", "2024-03-09", 99.0),                 # backdated correction published later
                          ("C", "2024-02-01", "2024-03-10", 7.0)]))                # late-arriving history
    after = st.as_of("px", t)
    pd.testing.assert_frame_equal(before.drop(columns=["ingested_at"]), after.drop(columns=["ingested_at"]))


def test_asof_join_and_ordering(tmp_path):
    st = PITStore(tmp_path)
    st.write("f", facts([("A", "2024-01-01", "2024-01-02", 1.0), ("A", "2024-02-01", "2024-02-02", 2.0)]))
    dec = pd.DataFrame({"entity_id": ["A", "A", "A"], "decision_time": ["2024-02-05", "2024-01-01", "2024-01-15"]})
    out = st.asof_join(dec, "f", value_cols=["value"])
    assert out["value"].tolist()[0] == 2.0 and np.isnan(out["value"].tolist()[1]) and out["value"].tolist()[2] == 1.0


def test_write_rejects_impossible_timestamps_and_verify_detects_tampering(tmp_path):
    st = PITStore(tmp_path)
    with pytest.raises(ValueError):
        st.write("x", facts([("A", "2024-01-05", "2024-01-01", 1.0)]))
    rec = st.write("x", facts([("A", "2024-01-01", "2024-01-02", 1.0)]))
    assert st.verify("x") == []
    (tmp_path / rec["file"]).write_bytes(b"tampered")
    assert st.verify("x") == [f"changed {rec['file']}"]


def envelope(n, run, start_seq=0, t0="2026-12-04 04:00:00"):
    base = pd.Timestamp(t0, tz="UTC")
    rows = []
    for i in range(n):
        payload = json.dumps({"ltp": 100 + i, "run": run})
        rows.append({"event_id": f"{run}-{start_seq + i}", "schema_version": 1, "instrument_id": "dhan:NSE_EQ:2885",
                     "provider": "dhan", "feed": "quote", "source_ts": None, "received_at": base + pd.Timedelta(seconds=i),
                     "available_at": base + pd.Timedelta(seconds=i), "sequence": start_seq + i, "run_id": run,
                     "quality": 1, "session": "IN:REGULAR", "payload": payload,
                     "payload_hash": hashlib.sha256(payload.encode()).hexdigest()})
    return pd.DataFrame(rows, columns=ENVELOPE_COLUMNS)


def test_replay_is_deterministic_and_detects_gaps(tmp_path):
    a, b = envelope(50, "r1"), envelope(30, "r2", t0="2026-12-04 04:00:00.5")
    for i, df in enumerate((a, b)):
        pq.write_table(pa.Table.from_pandas(df, preserve_index=False), tmp_path / f"part-{i}.parquet")
    ev = load_events(tmp_path)
    assert len(ev) == 80 and ev["available_at"].is_monotonic_increasing
    h = stream_hash(ev)
    assert stream_hash(ev.sample(frac=1, random_state=3)) == h          # order comes from timestamps, not file order
    assert stream_hash(ev.drop(index=ev.index[10])) != h
    g = gaps(ev.drop(index=ev.index[ev["event_id"] == "r1-7"]))
    assert int(g.loc[g["run_id"] == "r1", "missing_sequences"].iloc[0]) == 1
