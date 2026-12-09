import os, socket, sys

import uvicorn


def lan_ip():
    """This PC's address on the local network (no data is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]


if __name__ == "__main__":
    hosted = "PORT" in os.environ or "RAILWAY_ENVIRONMENT" in os.environ
    lan = "--lan" in sys.argv
    port = int(os.environ.get("PORT", 8765))
    if hosted and len(os.environ.get("LEADAI_PASSWORD", "")) < 12:
        sys.exit("Set LEADAI_PASSWORD (12 characters or more) before running LeadAI online.")
    where = f"http://{lan_ip()}:{port}" if lan else f"http://localhost:{port}"
    print(f"LeadAI is running on port {port}" if hosted else f"LeadAI is running: open {where}", flush=True)
    uvicorn.run("app.main:app", host="0.0.0.0" if hosted or lan else "127.0.0.1", port=port, log_level="warning")
