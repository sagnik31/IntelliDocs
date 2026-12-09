"""Entry point of the frozen AI service (intellidocs-ai.exe) in the desktop build.

The launcher starts it as `intellidocs-ai.exe --host 127.0.0.1 --port N` with the
settings in its environment (see docs/adr/0014-desktop-release.md); uvicorn
shuts it down gracefully on the Ctrl+Break the launcher sends. `--check`
imports the service and exits, so a build can tell that the bundle is whole
without a database. `--replay <step_id>` runs `python -m pipeline.replay`
from the bundle, for `intellidocs.exe replay` (see
docs/adr/0006-durable-traceable-runs.md).
"""

import argparse
import multiprocessing
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="intellidocs-ai")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--check", action="store_true", help="import and exit")
    parser.add_argument("--replay", metavar="STEP_ID", help="replay a stored step")
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        # The service is only ever called by the API on this computer.
        parser.error("the AI service listens on this computer only")

    if args.replay is not None:
        from pipeline import replay

        return replay.main([args.replay])

    if args.check:
        import os

        os.environ.setdefault("INTELLIDOCS_WORKER", "0")
        import insights_service  # noqa: F401  (imports the whole service)

        print("intellidocs-ai: the bundle imports")
        return 0

    import uvicorn

    from insights_service import app

    uvicorn.run(app, host=args.host, port=args.port, workers=1, log_level="info")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
