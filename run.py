import argparse

from dotenv import load_dotenv

load_dotenv()
parser = argparse.ArgumentParser(description="WorkForce HRMS server")
parser.add_argument("--port", type=int, default=5000)
parser.add_argument("--host", default="127.0.0.1", help="Bind address; defaults to this computer only")
args = parser.parse_args()
from app import create_app

app = create_app()
if __name__ == "__main__":
    app.run(host=args.host, port=args.port, debug=False)
