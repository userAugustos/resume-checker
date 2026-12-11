"""A local page for screening resumes on CanyonOS.

The browser cannot call CanyonOS itself: its API answers no other origin, and the group's API
key must not reach page JavaScript. This server holds the key, sends the request, and writes the
same files the `screen` command writes, into one folder per run under web-runs/. It serves the
page built in web/dist; `npm run dev` in web/ serves it with live reload and sends /api here."""

import argparse
import base64
import binascii
import json
import secrets
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .__main__ import run_screen
from .canyon import connect

ROOT = Path(__file__).resolve().parent.parent
RUNS = ROOT / "web-runs"
SAMPLE = ROOT / "examples" / "sample"
DIST = ROOT / "web" / "dist"
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
MAX_BODY = 100 * 1024 * 1024
DEV_PORT = 5173
DOWNLOADS = {"shortlist.xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "structure.html": "text/html; charset=utf-8"}

runs = {}
runs_lock = threading.Lock()


class BadRequest(ValueError):
    pass


def decode(value, what):
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, TypeError) as exc:
        raise BadRequest(f"{what} is not valid base64") from exc


def start_run(canyon, body):
    resumes = body.get("resumes") or []
    if not resumes:
        raise BadRequest("Add at least one resume PDF.")
    run_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    folder = RUNS / run_id
    folder.mkdir(parents=True)
    for name, field in (("JD.docx", "jd_docx"), ("Rubric.docx", "rubric_docx")):
        data = decode(body[field], name) if body.get(field) else (SAMPLE / name).read_bytes()
        (folder / name).write_bytes(data)
    names = set()
    for resume in resumes:
        name = Path(str(resume.get("file_name", ""))).name
        if not name.lower().endswith(".pdf") or name in names:
            raise BadRequest(f"Resume names must be distinct .pdf files: {name!r}")
        names.add(name)
        (folder / name).write_bytes(decode(resume.get("data", ""), name))

    max_cost = body.get("max_cost")
    max_cost = float(max_cost) if max_cost not in (None, "") else None
    arguments = {
        "jd_docx": base64.b64encode((folder / "JD.docx").read_bytes()).decode(),
        "rubric_docx": base64.b64encode((folder / "Rubric.docx").read_bytes()).decode(),
        "resumes": [{"file_name": n, "data": base64.b64encode((folder / n).read_bytes()).decode()} for n in sorted(names)],
        "answers": {},
        "settings": {},
    }
    state = {"run_id": run_id, "state": "sending", "request_id": None, "canyon_state": None, "error": None,
             "folder": str(folder), "started": time.time(), "summary": None, "max_cost": max_cost}
    with runs_lock:
        runs[run_id] = state

    def on_poll(request_id, canyon_state):
        state.update(state="running", request_id=request_id, canyon_state=canyon_state)

    def work():
        try:
            result = run_screen(canyon, folder, arguments, max_cost, on_poll)
            state.update(state="done", summary=summarize(folder, result), finished=time.time())
        except Exception as exc:
            traceback.print_exc()
            state.update(state="error", error=str(exc), finished=time.time())

    threading.Thread(target=work, name=f"run-{run_id}", daemon=True).start()
    return state


def open_questions(candidate, questions):
    answered = {a["question_id"] for a in candidate.get("logistics_resume", []) + candidate.get("logistics_answers", []) if a["answered"]}
    return [{"title": q["title"], "question": q["question"]} for q in questions if q["id"] not in answered]


def distinct_flags(flags):
    """The adversary passes often quote the same text; show each quote once, with every kind
    of finding it drew and its highest severity."""
    order = {"high": 0, "medium": 1, "low": 2}
    grouped = {}
    for flag in sorted(flags, key=lambda f: order[f["severity"]]):
        mark = " ".join(flag["quote"].lower().split())[:60]
        entry = grouped.setdefault(mark, {"quote": flag["quote"], "severity": flag["severity"], "kinds": [], "explanation": flag.get("explanation", "")})
        if flag["kind"] not in entry["kinds"]:
            entry["kinds"].append(flag["kind"])
    return list(grouped.values())


def candidate_view(row, candidate, result, status):
    requirements = {r["id"]: r for r in result["requirements"]}
    weights = {w["criterion"]["id"]: w for w in result["weight_rows"]}
    return {
        "key": row["key"],
        "name": row["key"].replace("_", " "),
        "status": status,
        "rank": row.get("rank"),
        "shortlisted": status == "ranked" and row["rank"] <= result["plan"]["shortlist_size"],
        "total": round(row["total"], 1),
        "se": round(row["se"], 1),
        "spent_usd": candidate.get("spent_usd"),
        "requirements": [
            {"id": rid, "text": requirements[rid]["requirement"], "verdict": r["verdict"], "pending": r["pending_answer"],
             "missed": rid in row["missed"]}
            for rid, r in row["requirements"].items()
        ],
        "criteria": [
            {"id": cid, "name": weights[cid]["criterion"]["name"], "weight": round(weights[cid]["weight"], 1),
             "score": None if summary["score"] is None else round(summary["score"], 1),
             "no_evidence": bool(summary.get("no_evidence")), "quote": summary.get("quote") or "",
             "views": len(summary["views"])}
            for cid, summary in sorted(row["summaries"].items(), key=lambda item: -weights[item[0]]["weight"])
        ],
        "flags": distinct_flags(candidate.get("flags", [])),
        "questions": open_questions(candidate, result["questions"]),
        "errors": candidate.get("errors", []),
    }


def summarize(folder, result):
    table = result["table"]
    return {
        "request_id": result["run"]["request_id"],
        "spent_usd": result["run"]["spent_usd"],
        "notes": result["run"]["notes"],
        "shortlist_size": result["plan"]["shortlist_size"],
        "criteria": [{"name": r["criterion"]["name"], "weight": round(r["weight"], 1)} for r in sorted(result["weight_rows"], key=lambda r: -r["weight"])],
        "requirements": [r["requirement"] for r in result["requirements"]],
        "candidates": [candidate_view(row, result["candidates"][row["key"]], result, "ranked") for row in table["ranked"]]
        + [candidate_view(row, result["candidates"][row["key"]], result, "held") for row in table["held"]],
    }


def load_saved_runs():
    """Finished runs from earlier sessions, read back from the result each one saved."""
    for saved in sorted(RUNS.glob("*/.screening/*.json")):
        folder = saved.parent.parent
        try:
            data = json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        result, events = data["result"], data["events"]
        result["run"]["spent_usd"] = round(sum(e["cost_usd"] for e in events) + result["run"].get("unattributed_usd", 0.0), 4)
        runs[folder.name] = {
            "run_id": folder.name, "state": "done", "request_id": result["run"]["request_id"], "canyon_state": "done",
            "error": None, "folder": str(folder), "started": saved.stat().st_mtime, "max_cost": None,
            "summary": summarize(folder, result), "duration_s": round(max((e["end"] for e in events), default=0)),
        }


def run_listing():
    with runs_lock:
        states = sorted(runs.values(), key=lambda r: -r["started"])
    return [
        {"run_id": r["run_id"], "state": r["state"], "started": r["started"],
         "candidates": [c["name"] for c in (r["summary"] or {}).get("candidates", [])],
         "spent_usd": (r["summary"] or {}).get("spent_usd")}
        for r in states
    ]


class Handler(BaseHTTPRequestHandler):
    canyon = None
    port = 0

    def do_GET(self):
        parts = [p for p in self.path.split("?")[0].split("/") if p]
        if not parts or parts[0] != "api":
            return self._static(parts)
        if parts == ["api", "runs"]:
            return self._json(HTTPStatus.OK, {"runs": run_listing()})
        if parts == ["api", "destination"]:
            return self._json(HTTPStatus.OK, {"destination": self.canyon.destination})
        if len(parts) >= 3 and parts[:2] == ["api", "runs"]:
            with runs_lock:
                state = runs.get(parts[2])
            if state is None:
                return self._json(HTTPStatus.NOT_FOUND, {"error": "No such run."})
            if len(parts) == 3:
                elapsed = state.get("duration_s") or round((state.get("finished") or time.time()) - state["started"])
                return self._json(HTTPStatus.OK, {**state, "elapsed_s": elapsed})
            if len(parts) == 5 and parts[3] == "files" and parts[4] in DOWNLOADS:
                path = Path(state["folder"]) / parts[4]
                if path.is_file():
                    return self._send(HTTPStatus.OK, path.read_bytes(), DOWNLOADS[parts[4]], download=parts[4] if parts[4].endswith(".xlsx") else None)
        return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    def do_POST(self):
        if self.path != "/api/runs":
            return self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        origin = self.headers.get("Origin")
        allowed = {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in (self.port, DEV_PORT)}
        if origin not in allowed:
            return self._json(HTTPStatus.FORBIDDEN, {"error": "Runs start only from this page."})
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send JSON."})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "The upload is empty or over 100 MB."})
        try:
            state = start_run(self.canyon, json.loads(self.rfile.read(length)))
        except (BadRequest, json.JSONDecodeError, ValueError) as exc:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        return self._json(HTTPStatus.ACCEPTED, {"run_id": state["run_id"]})

    def _static(self, parts):
        path = (DIST / "/".join(parts)).resolve() if parts else DIST / "index.html"
        if not path.is_file() or DIST.resolve() not in path.parents:
            path = DIST / "index.html"
        if not path.is_file():
            return self._send(HTTPStatus.NOT_FOUND, b"Build the page first: cd web && npm run build", "text/plain")
        self._send(HTTPStatus.OK, path.read_bytes(), STATIC_TYPES.get(path.suffix, "application/octet-stream"))

    def _json(self, status, value):
        self._send(status, json.dumps(value).encode(), "application/json")

    def _send(self, status, body, content_type, download=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        if not self.path.startswith("/api/runs/"):
            super().log_message(format, *args)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="screen-web", description="A local page that screens uploaded resumes on CanyonOS.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--machine", help="screen on the workflow deployed to this CanyonOS machine instead of the local stack")
    args = parser.parse_args(argv)
    Handler.canyon = connect(args.machine)
    load_saved_runs()
    Handler.port = args.port
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Open http://127.0.0.1:{args.port}  (screening on {Handler.canyon.destination}; runs are saved under {RUNS})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
