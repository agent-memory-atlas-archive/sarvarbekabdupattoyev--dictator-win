"""Trust the Windows certificate store for every outgoing HTTPS call (httpx, aiohttp, urllib, ssl).

Python's HTTP clients ship their own CA list (certifi), so a network that re-signs TLS with a company CA the
Windows store trusts (proxies, DLP products) fails with CERTIFICATE_VERIFY_FAILED in the bot, the model proxy and
the tools, while browsers work. `truststore` makes `ssl` verify against the operating system's store instead, so
Python trusts exactly what Windows trusts. Call `use_system_certs()` once, first thing in every entry point.
"""
from __future__ import annotations

_done = False


def use_system_certs() -> bool:
    """Idempotent; False when truststore isn't installed (verification then stays on certifi)."""
    global _done
    if _done:
        return True
    try:
        import truststore
    except ImportError:
        return False
    truststore.inject_into_ssl()
    _done = True
    return True
