"""Start the Outreach Engine dashboard.

    python run.py            only this computer   (http://127.0.0.1:5050)
    python run.py --phone    also your phone on the same Wi-Fi (needs a password in Settings)
"""
import argparse
import socket
import threading
import webbrowser

from engine import auth
from web.app import create_app


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "your-computer-ip"
    finally:
        s.close()


def main():
    parser = argparse.ArgumentParser(description="Outreach Engine dashboard")
    parser.add_argument("--port", type=int, default=5050)
    parser.add_argument("--phone", action="store_true", help="allow phones on the same Wi-Fi to open it")
    parser.add_argument("--no-browser", action="store_true", help="don't open the browser automatically")
    args = parser.parse_args()

    host = "127.0.0.1"
    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  Outreach Engine is running at {url}")
    if args.phone:
        if not auth.enabled():
            raise SystemExit(
                "\n  Set a password first: open the dashboard (python run.py), go to Settings > Password,\n"
                "  then start again with --phone. Without a password anyone on your Wi-Fi could use your keys.\n"
            )
        host = "0.0.0.0"
        print(f"  On your phone (same Wi-Fi): http://{lan_ip()}:{args.port}")
        print("  If it doesn't open, allow Python through Windows Firewall when asked.")
    print("  Press Ctrl+C here to stop it.\n")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    create_app().run(host=host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
