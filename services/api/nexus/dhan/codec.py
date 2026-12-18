"""Binary decoders for Dhan WebSocket feeds (little-endian, packed, no alignment padding).

India Live Market Feed (docs: "Live Market Feed"): 8-byte header
  [0] u8 feed response code, [1-2] message length, [3] u8 exchange segment, [4-7] security id.
US Global Stocks feed (docs: "Global Stocks Live Feed"): 11-byte header
  [0] u8 segment, [1-4] i32 scrip, [5-8] i32 scrip (dup), [9] u8 msg length, [10] u8 msg code.

The India decoder advances by the documented fixed packet sizes (the header length
field's semantics are not unambiguous in the docs); the US decoder uses MsgLength
first with the documented size table as fallback, exactly as the docs recommend.
Quantities documented as signed int are read unsigned (they are non-negative and
this extends range). Timestamps are returned raw; their epoch semantics must be
verified against a live session before being treated as exchange time.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

SEGMENTS = {0: "IDX_I", 1: "NSE_EQ", 2: "NSE_FNO", 3: "NSE_CURRENCY", 4: "BSE_EQ",
            5: "MCX_COMM", 7: "BSE_CURRENCY", 8: "BSE_FNO", 14: "INX_EQ"}
SEGMENT_CODES = {v: k for k, v in SEGMENTS.items()}


@dataclass
class FeedPacket:
    kind: str
    code: int
    segment: str
    security_id: int
    fields: dict = field(default_factory=dict)


# ----------------------------------------------------------------- India v2
HEADER = struct.Struct("<BHBI")
TICKER = struct.Struct("<fi")                 # ltp, ltt
PREV_CLOSE = struct.Struct("<fi")             # prev close, prev OI
QUOTE = struct.Struct("<fHifIIIffff")         # ltp ltq ltt atp volume tot_sell tot_buy open close high low
OI = struct.Struct("<I")
FULL = struct.Struct("<fHifIIIIIIffff")       # ltp ltq ltt atp vol tot_sell tot_buy oi oi_hi oi_lo open close high low
DEPTH = struct.Struct("<IIHHff")              # bid_qty ask_qty bid_orders ask_orders bid ask
DISCONNECT = struct.Struct("<H")
INDIA_SIZES = {2: 16, 4: 50, 5: 12, 6: 16, 7: 8, 8: 162, 50: 10}
assert HEADER.size == 8 and QUOTE.size == 42 and FULL.size == 54 and DEPTH.size == 20


def _depth(buf: bytes, off: int) -> list[dict]:
    levels = []
    for i in range(5):
        bq, aq, bo, ao, bp, ap = DEPTH.unpack_from(buf, off + i * DEPTH.size)
        levels.append({"bid_qty": bq, "ask_qty": aq, "bid_orders": bo, "ask_orders": ao,
                       "bid": bp, "ask": ap})
    return levels


def decode_india(buf: bytes) -> list[FeedPacket]:
    out: list[FeedPacket] = []
    off, n = 0, len(buf)
    while off < n:
        if n - off < HEADER.size:
            out.append(FeedPacket("truncated", -1, "", 0, {"remaining": n - off}))
            break
        code, mlen, seg, sid = HEADER.unpack_from(buf, off)
        segment = SEGMENTS.get(seg, str(seg))
        size = INDIA_SIZES.get(code)
        if size is None:
            out.append(FeedPacket("unknown", code, segment, sid, {"declared_length": mlen}))
            if HEADER.size <= mlen <= n - off:
                off += mlen
                continue
            break
        if n - off < size:
            out.append(FeedPacket("truncated", code, segment, sid, {"remaining": n - off, "expected": size}))
            break
        b = off + HEADER.size
        if code == 2:
            ltp, ltt = TICKER.unpack_from(buf, b)
            out.append(FeedPacket("ticker", code, segment, sid, {"ltp": ltp, "ltt": ltt}))
        elif code == 6:
            pc, poi = PREV_CLOSE.unpack_from(buf, b)
            out.append(FeedPacket("prev_close", code, segment, sid, {"prev_close": pc, "prev_oi": poi}))
        elif code == 4:
            v = QUOTE.unpack_from(buf, b)
            out.append(FeedPacket("quote", code, segment, sid, dict(zip(
                ("ltp", "ltq", "ltt", "atp", "volume", "total_sell_qty", "total_buy_qty",
                 "open", "close", "high", "low"), v))))
        elif code == 5:
            (oi,) = OI.unpack_from(buf, b)
            out.append(FeedPacket("oi", code, segment, sid, {"oi": oi}))
        elif code == 7:
            out.append(FeedPacket("market_status", code, segment, sid, {}))
        elif code == 8:
            v = FULL.unpack_from(buf, b)
            f = dict(zip(("ltp", "ltq", "ltt", "atp", "volume", "total_sell_qty", "total_buy_qty", "oi",
                          "oi_day_high", "oi_day_low", "open", "close", "high", "low"), v))
            f["depth"] = _depth(buf, b + FULL.size)
            out.append(FeedPacket("full", code, segment, sid, f))
        elif code == 50:
            (reason,) = DISCONNECT.unpack_from(buf, b)
            out.append(FeedPacket("disconnect", code, segment, sid, {"reason": reason}))
        off += size
    return out


def encode_india(kind: str, segment: str, security_id: int, **f) -> bytes:
    """Build packets for tests and fixtures (inverse of :func:`decode_india`)."""
    code = {"ticker": 2, "quote": 4, "oi": 5, "prev_close": 6, "market_status": 7, "full": 8, "disconnect": 50}[kind]
    head = HEADER.pack(code, INDIA_SIZES[code], SEGMENT_CODES[segment], security_id)
    if kind == "ticker":
        return head + TICKER.pack(f["ltp"], f["ltt"])
    if kind == "prev_close":
        return head + PREV_CLOSE.pack(f["prev_close"], f.get("prev_oi", 0))
    if kind == "quote":
        return head + QUOTE.pack(f["ltp"], f.get("ltq", 1), f["ltt"], f.get("atp", f["ltp"]), f.get("volume", 0),
                                 f.get("total_sell_qty", 0), f.get("total_buy_qty", 0), f.get("open", f["ltp"]),
                                 f.get("close", 0.0), f.get("high", f["ltp"]), f.get("low", f["ltp"]))
    if kind == "oi":
        return head + OI.pack(f["oi"])
    if kind == "market_status":
        return head
    if kind == "full":
        body = FULL.pack(f["ltp"], f.get("ltq", 1), f["ltt"], f.get("atp", f["ltp"]), f.get("volume", 0),
                         f.get("total_sell_qty", 0), f.get("total_buy_qty", 0), f.get("oi", 0), f.get("oi_day_high", 0),
                         f.get("oi_day_low", 0), f.get("open", f["ltp"]), f.get("close", 0.0),
                         f.get("high", f["ltp"]), f.get("low", f["ltp"]))
        depth = b"".join(DEPTH.pack(*lvl) for lvl in f.get("depth", [(0, 0, 0, 0, 0.0, 0.0)] * 5))
        return head + body + depth
    return head + DISCONNECT.pack(f["reason"])


# ------------------------------------------------------------ US (Global)
G_HEADER = struct.Struct("<BiiBB")
G_SIZES = {1: 27, 3: 27, 29: 18, 32: 15, 33: 19, 36: 19, 50: 13}
G_TRADE = struct.Struct("<fiii")      # ltp, volume, ltt, lut
G_OHLC = struct.Struct("<ffff")       # open, close, high, low (wire order per docs)
G_ONE = struct.Struct("<f")
G_TWO = struct.Struct("<ff")
G_STATUS = struct.Struct("<3si")
G_ERROR = struct.Struct("<h")
assert G_HEADER.size == 11


def decode_global(buf: bytes) -> list[FeedPacket]:
    out: list[FeedPacket] = []
    off, n = 0, len(buf)
    while off < n:
        if n - off < G_HEADER.size:
            out.append(FeedPacket("truncated", -1, "", 0, {"remaining": n - off}))
            break
        seg, sid, _sid2, mlen, code = G_HEADER.unpack_from(buf, off)
        size = mlen or G_SIZES.get(code, 0)
        if size < G_HEADER.size or off + size > n:
            out.append(FeedPacket("truncated" if size else "unknown", code, SEGMENTS.get(seg, str(seg)), sid,
                                  {"declared_length": mlen}))
            break
        b, segment = off + G_HEADER.size, SEGMENTS.get(seg, str(seg))
        if code == 1 and size >= 27:
            ltp, vol, ltt, lut = G_TRADE.unpack_from(buf, b)
            out.append(FeedPacket("trade", code, segment, sid, {"ltp": ltp, "volume": vol, "ltt": ltt, "lut": lut}))
        elif code == 3 and size >= 27:
            o, c, h, l = G_OHLC.unpack_from(buf, b)
            out.append(FeedPacket("ohlc", code, segment, sid, {"open": o, "close": c, "high": h, "low": l}))
        elif code == 32 and size >= 15:
            out.append(FeedPacket("prev_close", code, segment, sid, {"prev_close": G_ONE.unpack_from(buf, b)[0]}))
        elif code in (33, 36) and size >= 19:
            a, c2 = G_TWO.unpack_from(buf, b)
            if code == 33:
                out.append(FeedPacket("circuit", code, segment, sid, {"upper": a, "lower": c2}))
            else:
                out.append(FeedPacket("week52", code, segment, sid, {"high": a, "low": c2}))
        elif code == 29 and size >= 18:
            mtype, mstatus = G_STATUS.unpack_from(buf, b)
            out.append(FeedPacket("market_status", code, segment, sid,
                                  {"market_type": mtype.decode("ascii", "replace").strip("\x00"), "status": mstatus}))
        elif code == 50 and size >= 13:
            out.append(FeedPacket("error", code, segment, sid, {"reason": G_ERROR.unpack_from(buf, b)[0]}))
        else:
            out.append(FeedPacket("unknown", code, segment, sid, {"declared_length": mlen}))
        off += size
    return out


def encode_global(kind: str, security_id: int, **f) -> bytes:
    code = {"trade": 1, "ohlc": 3, "market_status": 29, "prev_close": 32, "circuit": 33, "week52": 36, "error": 50}[kind]
    head = G_HEADER.pack(14, security_id, security_id, G_SIZES[code], code)
    if kind == "trade":
        return head + G_TRADE.pack(f["ltp"], f.get("volume", 0), f.get("ltt", 0), f.get("lut", 0))
    if kind == "ohlc":
        return head + G_OHLC.pack(f["open"], f["close"], f["high"], f["low"])
    if kind == "prev_close":
        return head + G_ONE.pack(f["prev_close"])
    if kind == "circuit":
        return head + G_TWO.pack(f["upper"], f["lower"])
    if kind == "week52":
        return head + G_TWO.pack(f["high"], f["low"])
    if kind == "market_status":
        return head + G_STATUS.pack(f.get("market_type", "REG").encode()[:3], f.get("status", 1))
    return head + G_ERROR.pack(f["reason"])


# ----------------------------------------------------- closing auction (CAS)
# Docs ("CAS Live Feed", Pro): on the api-feed host, an 8-byte India header followed by
#   [8-11] f32 IEP, [12-15] i32 buy qty at IEP, [16-19] i32 sell qty at IEP,
#   [20-119] 5 x 20-byte depth (same layout as the India full packet), [120-123] i32 imbalance qty,
#   [124-127] f32 reference price  -> 128 bytes.
# Indicative index packet (33 bytes, header order differs): [0-1] i16 length, [2] u8 code, [3] u8 segment,
#   [4-24] 21-byte index name, [25-32] f64 indicative close.
# The annexure gives no feed response code for either packet, so they are recognised by their documented
# fixed sizes (an index packet starts with length 33; a CAS packet's first two bytes cannot read as 33).
CAS_SIZE = 128
CAS_HEAD = struct.Struct("<fii")      # IEP, buy qty, sell qty
CAS_TAIL = struct.Struct("<if")       # imbalance qty (signed), reference price
CAS_INDEX = struct.Struct("<hBB21sd")
assert CAS_INDEX.size == 33 and HEADER.size + CAS_HEAD.size + 5 * DEPTH.size + CAS_TAIL.size == CAS_SIZE


def decode_cas(buf: bytes) -> list[FeedPacket]:
    out: list[FeedPacket] = []
    off, n = 0, len(buf)
    while off < n:
        rem = n - off
        if rem >= CAS_INDEX.size and int.from_bytes(buf[off:off + 2], "little", signed=True) == CAS_INDEX.size:
            _len, code, seg, name, value = CAS_INDEX.unpack_from(buf, off)
            out.append(FeedPacket("cas_index", code, SEGMENTS.get(seg, str(seg)), 0,
                                  {"index": name.split(b"\0")[0].decode("ascii", "replace").strip(),
                                   "indicative_close": value}))
            off += CAS_INDEX.size
            continue
        if rem < HEADER.size:
            out.append(FeedPacket("truncated", -1, "", 0, {"remaining": rem}))
            break
        code, _mlen, seg, sid = HEADER.unpack_from(buf, off)
        segment = SEGMENTS.get(seg, str(seg))
        if code == 50 and rem >= HEADER.size + DISCONNECT.size:
            (reason,) = DISCONNECT.unpack_from(buf, off + HEADER.size)
            out.append(FeedPacket("disconnect", code, segment, sid, {"reason": reason}))
            off += HEADER.size + DISCONNECT.size
            continue
        if rem < CAS_SIZE:
            out.append(FeedPacket("truncated", code, segment, sid, {"remaining": rem, "expected": CAS_SIZE}))
            break
        b = off + HEADER.size
        iep, buy, sell = CAS_HEAD.unpack_from(buf, b)
        imbalance, ref = CAS_TAIL.unpack_from(buf, b + CAS_HEAD.size + 5 * DEPTH.size)
        out.append(FeedPacket("cas", code, segment, sid, {
            "iep": iep, "buy_qty": buy, "sell_qty": sell, "depth": _depth(buf, b + CAS_HEAD.size),
            "imbalance": imbalance, "ref_price": ref}))
        off += CAS_SIZE
    return out


def encode_cas(segment: str, security_id: int, *, iep: float, buy_qty: int, sell_qty: int, imbalance: int,
               ref_price: float, depth: list[tuple] | None = None, code: int = 9) -> bytes:
    """Fixture builder (inverse of :func:`decode_cas`). ``code`` is arbitrary: the docs do not define it."""
    levels = depth or [(0, 0, 0, 0, 0.0, 0.0)] * 5
    return (HEADER.pack(code, CAS_SIZE, SEGMENT_CODES[segment], security_id) + CAS_HEAD.pack(iep, buy_qty, sell_qty)
            + b"".join(DEPTH.pack(*lvl) for lvl in levels) + CAS_TAIL.pack(imbalance, ref_price))


def encode_cas_index(name: str, value: float, segment: str = "IDX_I", code: int = 9) -> bytes:
    return CAS_INDEX.pack(CAS_INDEX.size, code, SEGMENT_CODES[segment], name.encode("ascii")[:21], value)


# ------------------------------------------------------- 20 / 200-level depth
# Docs ("20 Level Market Depth", "Full Market Depth"): 12-byte header
#   [0-1] int16 message length (whole packet), [2] u8 response code (41 bid, 51 ask, 50 disconnect),
#   [3] u8 exchange segment, [4-7] int32 security id, [8-11] uint32 sequence (20-level) / row count (200-level)
# followed by 16-byte levels: float64 price, uint32 quantity, uint32 orders. Packets may be stacked.
DEPTH_HEADER = struct.Struct("<HBBII")
DEPTH_LEVEL = struct.Struct("<dII")
assert DEPTH_HEADER.size == 12 and DEPTH_LEVEL.size == 16


def decode_depth(buf: bytes, depth: int = 20) -> list[FeedPacket]:
    out: list[FeedPacket] = []
    off, n = 0, len(buf)
    while off < n:
        if n - off < DEPTH_HEADER.size:
            out.append(FeedPacket("truncated", -1, "", 0, {"remaining": n - off}))
            break
        mlen, code, seg, sid, extra = DEPTH_HEADER.unpack_from(buf, off)
        segment = SEGMENTS.get(seg, str(seg))
        if mlen < DEPTH_HEADER.size or off + mlen > n:
            out.append(FeedPacket("truncated", code, segment, sid, {"declared_length": mlen, "remaining": n - off}))
            break
        body = off + DEPTH_HEADER.size
        if code in (41, 51):
            available = (mlen - DEPTH_HEADER.size) // DEPTH_LEVEL.size
            rows = min(available, depth if depth == 20 else min(extra, 200))
            levels = [DEPTH_LEVEL.unpack_from(buf, body + i * DEPTH_LEVEL.size) for i in range(rows)]
            out.append(FeedPacket("depth_bid" if code == 41 else "depth_ask", code, segment, sid,
                                  {"levels": [(p, q, o) for p, q, o in levels if q > 0 and p > 0], "sequence": extra}))
        elif code == 50 and mlen >= DEPTH_HEADER.size + 2:
            (reason,) = struct.unpack_from("<h", buf, body)
            out.append(FeedPacket("disconnect", code, segment, sid, {"reason": reason}))
        else:
            out.append(FeedPacket("unknown", code, segment, sid, {"declared_length": mlen}))
        off += mlen
    return out


def encode_depth(side: str, segment: str, security_id: int, levels: list[tuple[float, int, int]],
                 depth: int = 20, reason: int | None = None) -> bytes:
    """Fixture builder (inverse of :func:`decode_depth`)."""
    if reason is not None:
        return DEPTH_HEADER.pack(14, 50, SEGMENT_CODES[segment], security_id, 0) + struct.pack("<h", reason)
    rows = levels + [(0.0, 0, 0)] * ((20 - len(levels)) if depth == 20 else 0)
    body = b"".join(DEPTH_LEVEL.pack(p, q, o) for p, q, o in rows)
    code = 41 if side == "bid" else 51
    return DEPTH_HEADER.pack(DEPTH_HEADER.size + len(body), code, SEGMENT_CODES[segment], security_id,
                             len(rows) if depth == 200 else 1) + body
