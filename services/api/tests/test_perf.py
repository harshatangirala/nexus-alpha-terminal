"""Hub throughput with 500 streaming instruments (synthetic catalog; prints measured numbers)."""
import asyncio
import time

from nexus.catalog import InstrumentCatalog
from nexus.contracts import Instrument
from nexus.hub import MarketHub
from nexus.providers import DemoProvider

from .conftest import FIXED


def big_catalog(n: int = 500) -> InstrumentCatalog:
    cat = InstrumentCatalog.curated()
    for i in range(n):
        cat.add(Instrument(key=f"dhan:NSE_EQ:{900000 + i}", segment="NSE_EQ", security_id=str(900000 + i),
                           symbol=f"SYN{i}", name=f"Synthetic {i}", exchange="NSE", instrument_type="EQUITY",
                           currency="INR", size_tier=1 + i % 5), 50 + i)
    return cat


def test_hub_keeps_up_with_500_instruments_and_3_connections(capsys):
    cat = big_catalog()
    keys = {f"dhan:NSE_EQ:{900000 + i}" for i in range(500)}
    clock = [FIXED]
    provider = DemoProvider(cat, lambda: clock[0])
    hub = MarketHub(provider, clock=lambda: clock[0], poll_s=1.0, stale_after_s=30)
    received = [0, 0, 0]
    payload_bytes = [0]

    def sender(i):
        async def send(msg):
            received[i] += len(msg["items"])
            payload_bytes[0] += sum(len(str(x)) for x in msg["items"][:1]) * len(msg["items"])
        return send

    for i in range(3):
        hub.register(i, sender(i))
        hub.subscribe(i, keys)

    async def run():
        polls, flushes = [], []
        for s in range(5):                       # 5 simulated seconds
            clock[0] = FIXED.replace(second=10 + s)
            t = time.perf_counter()
            await hub.poll_once()
            polls.append(time.perf_counter() - t)
            t = time.perf_counter()
            await hub.flush_once()
            flushes.append(time.perf_counter() - t)
        return polls, flushes

    polls, flushes = asyncio.run(run())
    with capsys.disabled():
        print(f"\n[perf] 500 instruments x 3 sockets: poll median {sorted(polls)[2]*1000:.0f} ms (first {polls[0]*1000:.0f} ms), "
              f"flush median {sorted(flushes)[2]*1000:.0f} ms, quotes delivered {sum(received)}, approx payload {payload_bytes[0]/5/1024:.0f} KiB/s")
    assert hub.status()["active_keys"] == 500 and all(r == 2500 for r in received)
    assert sorted(polls)[2] < 0.5 and sorted(flushes)[2] < 0.5      # leaves headroom inside the 1 s demo poll cycle
