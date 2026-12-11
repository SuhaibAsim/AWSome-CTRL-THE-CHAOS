#!/usr/bin/env python3
"""One-command start:  python run.py   (Python 3.9+, standard library only)

Options:
  --reset        wipe the local demo database back to the synthetic seed
  --port 8000    port (default 8000, or PORT in .env)
  --host 0.0.0.0 listen on the LAN so a phone can open the rider view
"""
import argparse

from mohalla_run.config import get_settings, load_dotenv
from mohalla_run.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Mohalla Run hackathon MVP")
    parser.add_argument("--reset", action="store_true", help="reset the demo database to the synthetic seed")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--host", default=None)
    args = parser.parse_args()
    load_dotenv()
    settings = get_settings(port=args.port, host=args.host)
    serve(settings, reset=args.reset)


if __name__ == "__main__":
    main()
