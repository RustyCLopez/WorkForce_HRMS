import argparse
import os

from dotenv import load_dotenv

load_dotenv()
parser = argparse.ArgumentParser(description="WorkForce HRMS server")
parser.add_argument("--port", type=int, default=5000)
parser.add_argument("--host", default="127.0.0.1", help="Bind address; defaults to this computer only")
parser.add_argument("--lan", action="store_true", help="Enable phone attendance on your local Wi-Fi/Ethernet network")
parser.add_argument("--lan-ip", help="Use a specific local IPv4 address for phone QR links (with --lan)")
args = parser.parse_args()
if args.lan_ip and not args.lan:
    parser.error("Use --lan-ip together with --lan.")
if not 1 <= args.port <= 65535:
    parser.error("Port must be between 1 and 65535.")
if args.lan:
    from scripts.phone_network import detect_lan_ip, usable_lan_ip
    try:
        phone_ip = args.lan_ip or detect_lan_ip()
    except RuntimeError as error:
        parser.error(str(error))
    if not usable_lan_ip(phone_ip):
        parser.error("Use this computer's private Wi-Fi/Ethernet IPv4 address for --lan-ip.")
    args.host = "0.0.0.0"
    os.environ["QR_BASE_URL"] = f"http://{phone_ip}:{args.port}"
    print(f"Phone attendance: http://{phone_ip}:{args.port}", flush=True)
    print("Connect the phone and computer to the same Wi-Fi. Generate a fresh QR in WorkForce.", flush=True)
    print("If Windows asks, allow Python on Private networks. Keep this server window open.", flush=True)
from app import create_app

app = create_app()
if __name__ == "__main__":
    app.run(host=args.host, port=args.port, debug=False)
