"""``python -m omnilog --config config.yaml``"""

from __future__ import annotations

import argparse
import sys

import uvicorn

from omnilog.app import OmniLogApp
from omnilog.config import ConfigError, load_config
from omnilog.ingest.http import create_api
from omnilog.observability.logging import setup_logging


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="omnilog", description="OmniLog log motoru")
    parser.add_argument("--config", "-c", default="config.yaml")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"yapılandırma hatası: {exc}", file=sys.stderr)
        return 2
    setup_logging(config.logging.level)
    api = create_api(OmniLogApp(config))
    uvicorn.run(
        api,
        host=args.host or config.ingest.http.host,
        port=args.port or config.ingest.http.port,
        log_config=None,
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
