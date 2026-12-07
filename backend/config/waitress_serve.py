"""Production web server for Windows installs without Docker (gunicorn does not run on Windows).

    python -m config.waitress_serve

Listens on 127.0.0.1 only: Caddy on the same machine terminates HTTPS and forwards here.
Caddy is the one trusted proxy, so its X-Forwarded-For / X-Forwarded-Proto are kept (waitress
drops them by default, which would make Django treat every request as plain HTTP).
"""

from __future__ import annotations

import os


def main() -> None:
    from waitress import serve

    from config.wsgi import application

    serve(
        application,
        listen=os.environ.get("WAITRESS_LISTEN", "127.0.0.1:8000"),
        threads=int(os.environ.get("WAITRESS_THREADS", "8")),
        channel_timeout=120,
        trusted_proxy="127.0.0.1",
        trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"},
        clear_untrusted_proxy_headers=True,
    )


if __name__ == "__main__":
    main()
