from __future__ import annotations

import uvicorn

from paimon_gateway.config import Settings


def main() -> None:
    settings = Settings.from_env()
    settings.validate()
    uvicorn.run(
        "paimon_gateway.app:build_app",
        factory=True,
        host=settings.bind_host,
        port=settings.bind_port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
        access_log=False,
    )


if __name__ == "__main__":
    main()
