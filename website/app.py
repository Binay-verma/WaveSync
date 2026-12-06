"""WaveSync project website and live demo (runs on the laptop).

    python website/app.py                      # site + live demo, ports COM7 (TX) and COM9 (RX)
    python website/app.py --tx COM5 --rx COM6  # other ports
    python website/app.py --no-demo            # information pages only, no serial ports

The demo page has two modes, each with its own sketches on the boards; switching uploads them:
  text demo        - hardware/demo/WaveSync_TX and WaveSync_RX (LIFI, typed messages, TEST)
  live comparison  - hardware/demo/WaveSync_TEXT_TX and WaveSync_RawLogger: the light samples
                     stream to the laptop and two receivers decode them in real time, one
                     without and one with flicker removal (website/live_stream.py)

Open http://127.0.0.1:5000 in a browser. The ports are opened once at start-up.
"""
import argparse
import os
import re
import sys
import threading
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_from_directory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content  # noqa: E402

# (endpoint, file name for the static export, nav title)
PAGES = [
    ("home", "index.html", "Home"),
    ("how", "how-it-works.html", "How it works"),
    ("hardware", "hardware.html", "Hardware"),
    ("results", "results.html", "Results"),
    ("compare", "compare.html", "Normal vs improved"),
    ("ai", "uno-and-ai.html", "Uno & AI"),
    ("demo", None, "Live demo"),
    ("team", "references.html", "References"),
]

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["STATIC_EXPORT"] = False
DEMO = None
LIVE = None
# Which sketches are on the boards: "text", "compare" or "unknown"; "switching" while uploading.
MODE = {"mode": "unknown", "busy": False, "message": "", "error": None}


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


def _switch(target):
    """Close the text-demo ports, upload the sketches for `target`, and start that mode."""
    def say(text):
        MODE["message"] = text
    try:
        DEMO.tx.close()
        DEMO.rx.close()
        DEMO.tx.status = DEMO.rx.status = "not opened"
        DEMO.tx.message = DEMO.rx.message = "closed while switching mode"
        if target == "text":
            from live_stream import upload
            build = LIVE.data_dir / ".build"
            say(f"Uploading the text-demo transmitter to {DEMO.tx.port} ...")
            upload(Path(__file__).resolve().parent.parent / "hardware" / "demo" / "WaveSync_TX", DEMO.tx.port, "", build)
            say(f"Uploading the text-demo receiver to {DEMO.rx.port} ...")
            upload(Path(__file__).resolve().parent.parent / "hardware" / "demo" / "WaveSync_RX", DEMO.rx.port, "", build)
            say("Starting the boards (transmitter first, then the receiver measures the room light) ...")
            DEMO.connect()
            ok = DEMO.tx.status == "ready" and DEMO.rx.status == "ready"
            MODE["mode"] = "text" if ok else "unknown"
            MODE["error"] = None if ok else "The boards did not start the text demo; see the board status below."
        else:
            LIVE.install_sketches(say)
            MODE["mode"] = "compare"
            MODE["error"] = None
        say("")
    except Exception as exc:
        MODE["mode"] = "unknown"
        MODE["error"] = str(exc)
        say("")
    finally:
        MODE["busy"] = False


@app.get("/api/mode")
def mode_state():
    if DEMO is None:
        abort(404)
    return jsonify(MODE)


@app.post("/api/mode")
def mode_switch():
    if DEMO is None:
        abort(404)
    target = (request.get_json(silent=True) or {}).get("mode")
    if target not in ("text", "compare"):
        return jsonify({"ok": False, "error": "Unknown mode."}), 400
    if MODE["busy"]:
        return jsonify({"ok": False, "error": "Already switching. Wait for it to finish."}), 400
    if LIVE.running or (DEMO.test.get("running")):
        return jsonify({"ok": False, "error": "Wait for the running recording or TEST to finish."}), 400
    MODE.update(busy=True, error=None, message="Starting ...")
    threading.Thread(target=_switch, args=(target,), daemon=True).start()
    return jsonify({"ok": True})


@app.get("/api/live/state")
def live_state():
    if LIVE is None:
        abort(404)
    return jsonify(LIVE.state())


@app.post("/api/live/start")
def live_start():
    if LIVE is None:
        abort(404)
    if MODE["mode"] != "compare" or MODE["busy"]:
        return jsonify({"ok": False, "error": "Switch the boards to 'Live comparison' first."}), 400
    try:
        LIVE.start()
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True})


@app.post("/api/live/text")
def live_text():
    if LIVE is None:
        abort(404)
    try:
        LIVE.set_text((request.get_json(silent=True) or {}).get("text", ""))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True})


@app.post("/api/live/stop")
def live_stop():
    if LIVE is None:
        abort(404)
    LIVE.stop()
    return jsonify({"ok": True})


RUN_ID = re.compile(r"^\d{8}_\d{6}$")


def _runs_dir():
    from live_stream import DEFAULT_DATA_DIR
    return (LIVE.data_dir if LIVE is not None else DEFAULT_DATA_DIR) / "runs"


@app.route("/live-reports")
def live_reports():
    import live_report
    return render_template("live_reports.html", active="demo", runs=live_report.list_runs(_runs_dir().parent))


@app.route("/live-reports/<run_id>")
def live_report_page(run_id):
    if not RUN_ID.match(run_id):
        abort(404)
    path = _runs_dir() / run_id / "report.json"
    if not path.exists():
        abort(404)
    import json
    return render_template("live_report.html", active="demo", r=json.loads(path.read_text(encoding="utf-8")))


@app.route("/live-reports/<run_id>/<name>")
def live_report_file(run_id, name):
    if not RUN_ID.match(run_id) or not re.match(r"^[a-z_0-9]+\.png$", name):
        abort(404)
    return send_from_directory(_runs_dir() / run_id, name)


def _demo():
    if DEMO is None:
        abort(404)
    if MODE["mode"] != "text":
        raise RuntimeError("The boards are not in text-demo mode. Press 'Switch to text demo' first.")
    return DEMO


@app.get("/api/demo/state")
def demo_state():
    if DEMO is None:
        abort(404)
    return jsonify(DEMO.state(int(request.args.get("since", 0))))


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
    if DEMO is None:
        abort(404)
    DEMO.reset_counts()
    return jsonify({"ok": True})


@app.post("/api/demo/reconnect")
def demo_reconnect():
    try:
        _demo().reconnect()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True})


def main():
    global DEMO, LIVE
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tx", default=os.environ.get("WAVESYNC_TX_PORT", "COM7"), help="transmitter port")
    ap.add_argument("--rx", default=os.environ.get("WAVESYNC_RX_PORT", "COM9"), help="receiver port")
    ap.add_argument("--no-demo", action="store_true", help="do not open serial ports")
    ap.add_argument("--port", type=int, default=5000, help="web server port")
    args = ap.parse_args()
    if not args.no_demo:
        from demo_serial import Demo
        from live_stream import LiveStream
        DEMO = Demo(args.tx, args.rx)
        LIVE = LiveStream(args.tx, args.rx)
        print(f"Opening transmitter {args.tx} and receiver {args.rx} ...")
        DEMO.connect()
        for b in (DEMO.tx, DEMO.rx):
            print(f"  {b.role}: {b.status} - {b.message}")
        if DEMO.tx.status == "ready" and DEMO.rx.status == "ready":
            MODE["mode"] = "text"
        else:
            # Not the text-demo sketches (or a port problem). Free the ports so the live
            # comparison or an upload can use them; the page offers both switches.
            DEMO.tx.close()
            DEMO.rx.close()
            print("  The boards are not running the text demo. Choose a mode on the demo page.")
    print(f"Open http://127.0.0.1:{args.port} in a browser. Press Ctrl+C to stop.")
    # No reloader: it would start a second process that tries to open the same ports.
    app.run(host="127.0.0.1", port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
