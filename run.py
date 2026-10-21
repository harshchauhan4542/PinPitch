"""Start Outreach Engine locally for development.

    python run.py                 http://127.0.0.1:5050
    python run.py --port 8080
    python run.py --no-browser

Production runs under gunicorn instead: see DEPLOY.md.
"""
import argparse
import threading
import webbrowser

from web import create_app


def main():
    parser = argparse.ArgumentParser(description="Outreach Engine (development server)")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    args = parser.parse_args()

    app = create_app()
    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  Outreach Engine is running at {url}\n  Press Ctrl+C to stop it.\n")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
