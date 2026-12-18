"""Gateway behaviour: routes, guards (host/origin/CSRF), WebSockets, honest LIVE-mode gaps."""
import pytest
from starlette.websockets import WebSocketDisconnect

REL = "dhan:NSE_EQ:2885"


def test_health_and_mode(demo_client):
    body = demo_client.get("/api/v1/health").json()
    assert body["mode"] == "DEMO" and body["provider"] == "demo"


def test_search_with_exchange_filter(demo_client):
    res = demo_client.get("/api/v1/instruments/search", params={"q": "TCS NSE"}).json()
    assert res[0]["key"] == "dhan:NSE_EQ:11536"
    us = demo_client.get("/api/v1/instruments/search", params={"q": "AAPL US"}).json()
    assert us[0]["segment"] == "INX_EQ"


def test_instruments_batch_lookup(demo_client):
    res = demo_client.get("/api/v1/instruments", params={"keys": f"{REL},dhan:NSE_EQ:999999999,dhan:IDX_I:13,{REL}"}).json()
    assert [i["key"] for i in res] == [REL, "dhan:IDX_I:13"]           # de-duplicated, unknown skipped, order kept
    assert demo_client.get("/api/v1/instruments", params={"keys": ""}).status_code == 422


def test_quotes_candles_and_validation(demo_client):
    qs = demo_client.get("/api/v1/quotes", params={"keys": f"{REL},dhan:IDX_I:13"}).json()
    assert [q["key"] for q in qs] == [REL, "dhan:IDX_I:13"] and all(q["prov"]["status"] == "SIMULATED" for q in qs)
    assert demo_client.get("/api/v1/quotes", params={"keys": "dhan:NSE_EQ:999999999"}).status_code == 404
    cs = demo_client.get("/api/v1/candles", params={"key": REL, "interval": "15"}).json()
    assert cs["interval"] == "15" and cs["candles"] and cs["tz"] == "Asia/Kolkata"
    assert demo_client.get("/api/v1/candles", params={"key": REL, "interval": "7"}).status_code == 422


def test_panels_endpoints(demo_client):
    assert demo_client.get("/api/v1/news", params={"scope": "watchlist"}).status_code == 200
    assert len(demo_client.get("/api/v1/movers", params={"category": "losers", "limit": 5}).json()) == 5
    assert demo_client.get("/api/v1/sectors").json()[0]["prov"]["status"] == "SIMULATED"
    ribbon = demo_client.get("/api/v1/ribbon").json()
    assert ribbon[0]["label"] == "NIFTY 50" and all(r["value"] for r in ribbon)
    assert {c["state"] for c in demo_client.get("/api/v1/providers/health").json()["capabilities"]} <= {"simulated", "unavailable"}


def test_watchlist_add_remove(demo_client):
    wl = demo_client.get("/api/v1/watchlists").json()[0]
    assert demo_client.post(f"/api/v1/watchlists/{wl['id']}/items", json={"instrument_key": "dhan:NSE_EQ:1964"}).json()["added"]
    assert "dhan:NSE_EQ:1964" in demo_client.get("/api/v1/watchlists").json()[0]["keys"]
    assert demo_client.delete(f"/api/v1/watchlists/{wl['id']}/items/dhan:NSE_EQ:1964").json()["removed"]
    assert demo_client.post(f"/api/v1/watchlists/{wl['id']}/items", json={"instrument_key": "nope:x:1"}).status_code == 404


def test_csrf_host_and_origin_guards(demo_client):
    wl = demo_client.get("/api/v1/watchlists").json()[0]
    no_header = demo_client.post(f"/api/v1/watchlists/{wl['id']}/items", json={"instrument_key": REL},
                                 headers={"X-Nexus-Client": ""})
    assert no_header.status_code == 403
    assert demo_client.get("/api/v1/health", headers={"Host": "evil.example:8730"}).status_code == 403
    assert demo_client.get("/api/v1/health", headers={"Origin": "https://evil.example"}).status_code == 403
    assert demo_client.get("/api/v1/health", headers={"Origin": "http://localhost:5173"}).status_code == 200


def test_alert_lifecycle(demo_client):
    body = {"instrument_key": REL, "condition": "price_above", "threshold": 1.0, "session_only": False}
    rule = demo_client.post("/api/v1/alerts", json=body).json()
    assert rule["id"] and rule["state"]["armed"]
    assert demo_client.post("/api/v1/alerts", json={**body, "threshold": "nan"}).status_code == 422
    assert demo_client.patch(f"/api/v1/alerts/{rule['id']}", json={"enabled": False}).json()["enabled"] is False
    prev = demo_client.post("/api/v1/alerts/preview", json={"rule": body, "values": [0.5, 2, 3]}).json()
    assert [p["fired"] for p in prev] == [False, True, False]
    assert demo_client.delete(f"/api/v1/alerts/{rule['id']}").json()["deleted"]
    assert demo_client.delete(f"/api/v1/alerts/{rule['id']}").status_code == 404


def test_ws_market_subscribe_snapshot(demo_client):
    with demo_client.websocket_connect("/ws/market") as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"op": "subscribe", "keys": [REL, "bogus:key:1"]})
        msg = ws.receive_json()
        assert msg["type"] == "quotes" and [i["key"] for i in msg["items"]] == [REL]
        ws.send_json({"op": "ping"})
        assert ws.receive_json()["type"] == "pong"


def test_ws_rejects_foreign_origin(demo_client):
    with pytest.raises(WebSocketDisconnect):
        with demo_client.websocket_connect("/ws/market", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_live_mode_without_credentials_is_honest(live_client_unconfigured):
    c = live_client_unconfigured
    assert c.get("/api/v1/health").json()["mode"] == "LIVE_READ_ONLY"
    q = c.get("/api/v1/quotes", params={"keys": REL}).json()[0]
    assert q["last"] is None and q["prov"]["status"] == "UNAVAILABLE"
    ribbon = c.get("/api/v1/ribbon").json()
    assert all(r["value"] is None and r["prov"]["status"] == "UNAVAILABLE" for r in ribbon)
    assert c.get("/api/v1/candles", params={"key": REL, "interval": "D"}).json()["candles"] == []
    assert all(m["value"] is None for m in c.get("/api/v1/macro").json())
    assert c.get("/api/v1/instruments/search", params={"q": "SPX"}).json() == []   # demo-only instruments absent
    health = c.get("/api/v1/providers/health").json()
    assert health["provider"]["configured"] is False and health["provider"]["token_expires_at"] is None
