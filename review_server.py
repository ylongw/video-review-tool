#!/usr/bin/env python3
"""CLI entrypoint for video-review-tool."""
from __future__ import annotations

from server.app import ReusableThreadingHTTPServer, ReviewApp, ReviewHandler
from server.config import build_arg_parser, get_local_addresses, load_config


def main():
    args = build_arg_parser().parse_args()
    cfg = load_config(args)
    app = ReviewApp(cfg)
    app.warm()

    srv = ReusableThreadingHTTPServer((cfg.host, cfg.port), ReviewHandler, app)
    net = get_local_addresses()
    print(f"video-review-tool v3 listening on http://{cfg.host}:{cfg.port}", flush=True)
    print(f"  Video Studio:  http://{net['local_hostname']}:{cfg.port}/", flush=True)
    print(f"  Cover Studio:  http://{net['local_hostname']}:{cfg.port}/covers", flush=True)
    for a in net["addresses"]:
        print(f"  {a['kind'].upper()} ({a['interface']}): http://{a['ip']}:{cfg.port}/", flush=True)
    print(f"  Projects root: {app.projects_root}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
