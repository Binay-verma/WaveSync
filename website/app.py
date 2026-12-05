"""WaveSync project website and live demo (runs on the laptop).

    python website/app.py                      # site + live demo, ports COM7 (TX) and COM9 (RX)
    python website/app.py --tx COM5 --rx COM6  # other ports
    python website/app.py --no-demo            # information pages only, no serial ports

Open http://127.0.0.1:5000 in a browser. The ports are opened once at start-up.
"""
import argparse
import os
import sys
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content  # noqa: E402

# (endpoint, file name for the static export, nav title)
PAGES = [
    ("home", "index.html", "Home"),
    ("problem", "problem.html", "The problem"),
    ("hardware", "hardware.html", "Hardware"),
    ("how", "how-it-works.html", "How it works"),
    ("dataset", "dataset.html", "Dataset"),
    ("results", "results.html", "Results"),
    ("uno", "uno.html", "Running on the Uno"),
    ("ai", "ai-status.html", "AI status"),
    ("demo", None, "Live demo"),
    ("team", "team.html", "Team & references"),
]

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["STATIC_EXPORT"] = False
DEMO = None


@app.context_processor
def helpers():
    static = app.config["STATIC_EXPORT"]

    def page_url(endpoint):
        for ep, fname, _ in PAGES:
            if ep == endpoint:
                if static:
                    return fname
                return "/" if ep == "home" else "/" + (fname[:-5] if fname else ep)
        raise KeyError(endpoint)

    def asset(path):
        return ("static/" if static else "/static/") + path

    nav = [(ep, title) for ep, fname, title in PAGES if not (static and fname is None)]
    return {"page_url": page_url, "asset": asset, "nav": nav, "static_export": static, **content.all_context()}


def _page(endpoint, template):
    def view():
        return render_template(template, active=endpoint)
    view.__name__ = endpoint
    return view


for _ep, _fname, _title in PAGES:
    if _ep == "demo":
        continue
    _rule = "/" if _ep == "home" else "/" + _fname[:-5]
    app.add_url_rule(_rule, _ep, _page(_ep, f"{_ep}.html"))


@app.route("/demo")
def demo():
    return render_template("demo.html", active="demo", demo_enabled=DEMO is not None)


def _demo():
    if DEMO is None:
        abort(404)
    return DEMO


@app.get("/api/demo/state")
def demo_state():
    return jsonify(_demo().state(int(request.args.get("since", 0))))


@app.post("/api/demo/send")
def demo_send():
    try:
        _demo().send_text((request.get_json(silent=True) or {}).get("text", ""))
    except (ValueError, RuntimeError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True})


@app.post("/api/demo/command")
def demo_command():
    try:
        _demo().command((request.get_json(silent=True) or {}).get("command", ""))
    except (ValueError, RuntimeError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True})


@app.post("/api/demo/reset")
def demo_reset():
    _demo().reset_counts()
    return jsonify({"ok": True})


@app.post("/api/demo/reconnect")
def demo_reconnect():
    _demo().reconnect()
    return jsonify({"ok": True})


def main():
    global DEMO
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tx", default=os.environ.get("WAVESYNC_TX_PORT", "COM7"), help="transmitter port")
    ap.add_argument("--rx", default=os.environ.get("WAVESYNC_RX_PORT", "COM9"), help="receiver port")
    ap.add_argument("--no-demo", action="store_true", help="do not open serial ports")
    ap.add_argument("--port", type=int, default=5000, help="web server port")
    args = ap.parse_args()
    if not args.no_demo:
        from demo_serial import Demo
        DEMO = Demo(args.tx, args.rx)
        print(f"Opening transmitter {args.tx} and receiver {args.rx} ...")
        DEMO.connect()
        for b in (DEMO.tx, DEMO.rx):
            print(f"  {b.role}: {b.status} - {b.message}")
    print(f"Open http://127.0.0.1:{args.port} in a browser. Press Ctrl+C to stop.")
    # No reloader: it would start a second process that tries to open the same ports.
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
