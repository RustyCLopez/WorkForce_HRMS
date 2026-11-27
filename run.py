import argparse
import os

from dotenv import load_dotenv

def server_options(argv=None):
    from scripts.phone_network import detect_lan_ip, usable_lan_ip

    parser = argparse.ArgumentParser(description="WorkForce HRMS server (same-Wi-Fi phone access by default)")
    parser.add_argument("--port", type=int, default=5000)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--lan", action="store_true", help="Enable same-network phone access (the default)")
    mode.add_argument("--local-only", action="store_true", help="Run on this computer only; phone QR is unavailable")
    parser.add_argument("--host", help="Bind to a specific local interface instead of all interfaces")
    parser.add_argument("--lan-ip", help="Use this computer's specific Wi-Fi/Ethernet IPv4 address for QR links")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    if args.local_only:
        if args.lan_ip or args.host not in {None, "127.0.0.1", "localhost"}:
            parser.error("--local-only uses 127.0.0.1 and cannot use a LAN address.")
        args.host = "127.0.0.1"
        args.qr_base_url = ""
        return args
    if args.host not in {None, "0.0.0.0"} and not usable_lan_ip(args.host):
        parser.error("Use your private IPv4 address for --host, or --local-only for computer-only access.")
    try:
        phone_ip = args.lan_ip or (args.host if usable_lan_ip(args.host or "") else detect_lan_ip())
    except RuntimeError as error:
        parser.error(f"{error} Use --local-only for computer-only access.")
    if not usable_lan_ip(phone_ip):
        parser.error("Use this computer's private Wi-Fi/Ethernet IPv4 address for --lan-ip.")
    if args.host not in {None, "0.0.0.0", phone_ip}:
        parser.error("--host and --lan-ip must use the same interface address.")
    args.host = args.host or "0.0.0.0"
    args.qr_base_url = f"http://{phone_ip}:{args.port}"
    return args


def main():
    load_dotenv()
    args = server_options()
    os.environ["QR_BASE_URL"] = args.qr_base_url
    if args.local_only:
        print(f"Computer-only access: http://127.0.0.1:{args.port}", flush=True)
    else:
        print(f"Phone attendance: {args.qr_base_url}", flush=True)
        print("Connect the phone and computer to the same Wi-Fi. Generate a fresh QR in WorkForce.", flush=True)
        print("If Windows asks, allow Python on Private networks. Keep this server window open.", flush=True)
    from app import create_app

    app = create_app()
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
