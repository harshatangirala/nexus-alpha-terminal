"""Read-only allowlist for Dhan v2 REST calls.

Every request is classified here BEFORE any network I/O; anything not listed
raises :class:`ReadOnlyViolation`. Allowlisting is by method + exact path shape,
not by HTTP verb, because some GET endpoints have side effects.

Deliberately NOT allowed (state-changing or side effects):
  POST/PUT/DELETE /orders*, /super/orders*, /forever/*, /alerts/* (conditional orders),
  DELETE /positions (exit all), POST /positions/convert, POST /killswitch, POST|DELETE /pnlExit,
  GET /edis/tpin (sends an SMS), POST /edis/*, /ip/* (static IP changes),
  GET /RenewToken (token rotation lives in nexus/tokens.py, its own client, never via this allowlist),
  /globalstocks/orders (POST/PUT/DELETE), /globalstocks/transEstimate, margin calculators (POST, Stage 3+).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


class ReadOnlyViolation(PermissionError):
    """Raised when code attempts a Dhan call that is not on the read-only allowlist."""


@dataclass(frozen=True)
class Endpoint:
    method: str
    pattern: str
    category: str   # rate-limit bucket: quote | data | option_chain | non_trading

    def matches(self, method: str, path: str) -> bool:
        return method.upper() == self.method and re.fullmatch(self.pattern, path) is not None


READ_ONLY: tuple[Endpoint, ...] = (
    Endpoint("GET", r"/profile", "non_trading"),
    Endpoint("POST", r"/marketfeed/(ltp|ohlc|quote)", "quote"),
    Endpoint("POST", r"/charts/(historical|intraday|rollingoption)", "data"),
    Endpoint("POST", r"/optionchain(/expirylist)?", "option_chain"),
    Endpoint("POST", r"/data/(technical|marketmovers|newsheadline|companyinfo)", "data"),
    Endpoint("GET", r"/(holdings|positions|fundlimit|orders|trades|killswitch|pnlExit|super/orders)", "non_trading"),
    Endpoint("GET", r"/(orders|trades)/[0-9]{1,30}", "non_trading"),
    Endpoint("GET", r"/trades/\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}/\d{1,4}", "non_trading"),
    Endpoint("GET", r"/ledger\?from-date=\d{4}-\d{2}-\d{2}&to-date=\d{4}-\d{2}-\d{2}", "non_trading"),
    Endpoint("GET", r"/globalstocks/(holdings|fundlimit|marketstatus|orders|trades)", "non_trading"),
)


def classify(method: str, path: str) -> Endpoint:
    for ep in READ_ONLY:
        if ep.matches(method, path):
            return ep
    raise ReadOnlyViolation(f"{method.upper()} {path} is not on the NEXUS read-only allowlist")
