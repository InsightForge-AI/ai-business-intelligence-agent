"""Run the app: python -m insightforge [--host HOST] [--port PORT]"""

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="insightforge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run("insightforge.api:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
