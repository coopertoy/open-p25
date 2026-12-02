"""Production entry point: ``python -m app``.

Runs uvicorn with settings Open-P25 depends on:

* ``http="h11"`` - SDRTrunk's Rdio Scanner uploader uses Java's HttpClient with
  HTTP/2 preferred. On a plain http:// URL that client sends each upload with
  ``Connection: Upgrade, HTTP2-Settings`` / ``Upgrade: h2c``. uvicorn's default
  httptools parser stops reading the request at that point and the multipart body
  is lost ("incomplete call data: no talkgroup", then "Invalid HTTP request
  received" for the leftover bytes). The h11 implementation declines the upgrade,
  reads the whole body and answers over HTTP/1.1, which Java accepts.
  Covered by tests/test_http_server.py.
* proxy headers trusted only from ``OPEN_P25_TRUSTED_PROXIES`` (default: loopback and
  Docker's private 172.16.0.0/12 range, where a cloudflared / reverse-proxy container
  normally connects from). X-Forwarded-For from any other address is ignored, so a
  LAN client cannot spoof its address past the SDRTrunk allow-list or login throttling.
"""
from __future__ import annotations

import logging
import os

import uvicorn

DEFAULT_TRUSTED = "127.0.0.1,::1,172.16.0.0/12"


class _DeclinedUpgradeFilter(logging.Filter):
    """uvicorn warns on every declined h2c upgrade; SDRTrunk sends one per call."""

    seen = False

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage().startswith("Unsupported upgrade request"):
            if not _DeclinedUpgradeFilter.seen:
                _DeclinedUpgradeFilter.seen = True
                record.levelno, record.levelname = logging.INFO, "INFO"
                record.msg = ("Declined an HTTP/2 cleartext (h2c) upgrade request and answered over HTTP/1.1 "
                              "(normal for SDRTrunk uploads; logged once).")
                record.args = ()
                return True
            return False
        return True


def config(**overrides) -> uvicorn.Config:
    trusted = os.environ.get("OPEN_P25_TRUSTED_PROXIES", DEFAULT_TRUSTED)
    kwargs = dict(
        host=os.environ.get("OPEN_P25_HOST", "0.0.0.0"),
        port=int(os.environ.get("OPEN_P25_PORT", "8000")),
        http="h11",
        proxy_headers=True,
        forwarded_allow_ips=[t.strip() for t in trusted.split(",") if t.strip()],
        ws_ping_interval=20,
        ws_ping_timeout=20,
        timeout_graceful_shutdown=10,
        workers=1,  # SQLite + in-process workers: never more than one
    )
    kwargs.update(overrides)
    return uvicorn.Config("app.main:app", **kwargs)


def main() -> None:
    logging.getLogger("uvicorn.error").addFilter(_DeclinedUpgradeFilter())
    uvicorn.Server(config()).run()


if __name__ == "__main__":
    main()
