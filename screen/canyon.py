import atexit
import base64
import hashlib
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import yaml

WORKFLOW_FOLDER = Path(__file__).resolve().parent.parent / "workflow" / "resume_screen"
RECORDS = Path.home() / ".canyonos" / "workflows"
MCP = Path.home() / ".canyonos" / "mcp"
KEYS = Path.home() / ".canyonos" / "keys"
MACHINE_API_PORT = 8080
ROOT_CALL = ".Workflow.screen"
TERMINAL_STATES = {"done", "error"}


class RequestFailed(RuntimeError):
    pass


class CanyonOS:
    """One deployed resume_screen workflow: its Workflow.screen route, its status URL and the
    API that keeps each request's trace."""

    def __init__(self, route_url, status_url, api_key, group_id, workflow_id, poll_seconds=4.0, tunnel=None, destination="local"):
        self.route = route_url
        self.status_url = status_url.rstrip("/")
        parts = urlsplit(route_url)
        self.api = f"{parts.scheme}://{parts.netloc}"
        self.group_id = group_id
        self.workflow_id = workflow_id
        self.http = httpx.Client(headers={"Authorization": f"Bearer {api_key}"} if api_key else {}, timeout=120)
        self.poll_seconds = poll_seconds
        self.tunnel = tunnel
        self.destination = destination

    def screen(self, arguments, max_cost_usd=None, timeout_seconds=6 * 3600, on_poll=None):
        body = dict(arguments)
        if max_cost_usd is not None:
            body["_context"] = {"max_cost": max_cost_usd}
        started_ms = time.time() * 1000
        request_id = self._send("POST", self.route, json=body)["request_id"]
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            status = self._send("GET", f"{self.status_url}/{request_id}")
            state = status.get("status")
            if on_poll:
                on_poll(request_id, state)
            if state == "done":
                return _unwrap(status.get("result")), request_id, started_ms
            if state == "error":
                raise RequestFailed(f"request {request_id} failed: {status.get('error')}")
            if state in ("input_required", "waiting_for_approval"):
                raise RequestFailed(f"request {request_id} is waiting for a person: {status.get('question') or state}")
            time.sleep(self.poll_seconds)
        raise RequestFailed(f"request {request_id} did not finish in {timeout_seconds / 3600:.0f} h")

    def trace(self, request_id, started_ms, wait_seconds=90):
        """The request's blocks (one per agent call and per model call, with cost and tokens) and
        the finished futures of the workflow since it started, which carry each call's parent.
        CanyonOS writes them a little after the request reports done, so this waits until the
        Workflow.screen call, which finishes last, is in both. A platform deployment serves no
        trace."""
        if not self.group_id:
            raise RequestFailed("this deployment serves no request trace")
        base = f"{self.api}/v1/workflow-groups/{self.group_id}/workflows/{self.workflow_id}"
        deadline = time.time() + wait_seconds
        while True:
            window = {"from": _iso(started_ms - 60_000), "to": _iso(time.time() * 1000 + 60_000)}
            trace = self._send("GET", f"{base}/requests/{request_id}", params=window)
            futures = self._send("GET", f"{base}/futures", params={"finished_after": int(started_ms - 60_000)}).get("futures", [])
            traced = {b["future_id"] for b in trace.get("blocks", []) if b.get("label", "").endswith(ROOT_CALL)}
            if traced & {f["id"] for f in futures if f["function"].endswith(ROOT_CALL)} or time.time() > deadline:
                return trace, futures
            time.sleep(self.poll_seconds)

    def _send(self, method, url, **kwargs):
        for attempt in range(6):
            try:
                if self.tunnel:
                    self.tunnel.ensure()
            except RequestFailed:
                time.sleep(2 ** attempt)
                continue
            try:
                response = self.http.request(method, url, **kwargs)
            except httpx.TransportError:
                time.sleep(2 ** attempt)
                continue
            if response.status_code in (429, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            if response.status_code >= 400:
                raise RequestFailed(f"{method} {url} answered {response.status_code}: {response.text[:500]}")
            try:
                return response.json()
            except json.JSONDecodeError:
                raise RequestFailed(f"{method} {url} answered {response.status_code} with no JSON: {response.text[:200]!r}")
        raise RequestFailed(f"{method} {url} kept failing")


def _iso(ms):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ms / 1000))


def _unwrap(result):
    if isinstance(result, str):
        result = json.loads(result)
    if isinstance(result, dict) and set(result) == {"value"}:
        result = result["value"]
        if isinstance(result, str):
            result = json.loads(result)
    return result


def connect(machine=None, deployment=None):
    """The deployed workflow, from `canyonos status` and the workflow group's record, from a
    machine's record when machine names one, or at a platform deployment's call URL. SCREEN_ROUTE_URL
    and SCREEN_API_KEY override what they find on this computer."""
    if machine:
        return connect_machine(machine)
    if deployment:
        return connect_deployment(deployment)
    status = _status() or {}
    group = status.get("workflow_group") or ""
    record = yaml.safe_load((RECORDS / group / "workflow_group.yaml").read_text()) if group else {}
    workflow_id = next(
        (w["workflow_id"] for w in (record.get("workflows") or {}).values() if Path(w["path"]) == WORKFLOW_FOLDER),
        None,
    )
    endpoint = status.get("endpoint") or {}
    route = os.environ.get("SCREEN_ROUTE_URL") or next(
        (r["url"] for r in endpoint.get("routes", []) if r.get("workflow_id") == workflow_id and r.get("agent") == "Workflow"),
        None,
    )
    if not route or not status.get("running"):
        raise SystemExit(
            "The resume_screen workflow is not running. Deploy it first:\n"
            f"  cd {WORKFLOW_FOLDER.parent} && canyonos deploy resume_screen --workflow-group resume-screen --serve false -y"
        )
    status_url = endpoint.get("status_url") or route.rsplit("/", 1)[0] + "/status"
    api_key = os.environ.get("SCREEN_API_KEY")
    if api_key is None:
        key_file = RECORDS / group / "api_key"
        api_key = key_file.read_text().strip() if key_file.is_file() else ""
    return CanyonOS(route, status_url, api_key, record["workflow_group_id"], workflow_id)


def _status():
    result = subprocess.run(["canyonos", "status", "--json"], cwd=WORKFLOW_FOLDER, capture_output=True, text=True)
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


class Tunnel:
    """An SSH forward from a local port to the machine's CanyonOS API. The API also answers on the
    machine's public address, but only over plain HTTP, and requests carry the group's key and
    the resumes. ssh trusts only the host key CanyonOS pinned when the machine was added."""

    def __init__(self, machine):
        self.machine = machine
        self.known_hosts = _pinned_known_hosts(machine)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.process = None
        atexit.register(self.close)
        self.ensure()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def ensure(self):
        if self.process and self.process.poll() is None:
            return
        m = self.machine
        self.process = subprocess.Popen(
            ["ssh", "-N", "-i", m["ssh_key_path"], "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
             "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={self.known_hosts}",
             "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
             "-L", f"127.0.0.1:{self.port}:127.0.0.1:{MACHINE_API_PORT}", f"{m['ssh_user']}@{m['host']}"],
            stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.process.poll() is not None:
                raise RequestFailed(f"the SSH tunnel to {m['name']} closed: {self.process.stderr.read().strip()}")
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.3)
        raise RequestFailed(f"the SSH tunnel to {m['name']} did not open in 30 s")

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
        Path(self.known_hosts).unlink(missing_ok=True)


def _pinned_known_hosts(machine):
    """A known_hosts file holding the key the machine offers now, written only when that key has
    the fingerprint CanyonOS pinned."""
    scan = subprocess.run(["ssh-keyscan", "-t", machine["host_key_type"].removeprefix("ssh-"), machine["host"]],
                          capture_output=True, text=True, timeout=30)
    for line in scan.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[1] != machine["host_key_type"]:
            continue
        digest = base64.b64encode(hashlib.sha256(base64.b64decode(parts[2])).digest()).decode().rstrip("=")
        if f"SHA256:{digest}" != machine["host_key_fingerprint"]:
            raise SystemExit(f"{machine['name']} offers host key SHA256:{digest}, not the pinned {machine['host_key_fingerprint']}. Not connecting.")
        handle, path = tempfile.mkstemp(prefix="screen-known-hosts-")
        with os.fdopen(handle, "w") as out:
            out.write(f"{machine['host']} {parts[1]} {parts[2]}\n")
        return path
    raise SystemExit(f"{machine['name']} at {machine['host']} did not offer an {machine['host_key_type']} host key.")


def connect_deployment(url):
    """A deployment on the CanyonOS platform (Stage or Production), at the call URL its page gives:
    .../deployments/<deployment id>/<workflow id>. Its key is SCREEN_API_KEY, else the only key
    saved in ~/.canyonos/keys."""
    route = url.rstrip("/")
    api_key = os.environ.get("SCREEN_API_KEY") or _only_saved_key()
    return CanyonOS(route, route.rsplit("/", 1)[0] + "/status", api_key, None, route.rsplit("/", 1)[1],
                    destination="the CanyonOS platform")


def _only_saved_key():
    keys = sorted(KEYS.glob("*.key")) if KEYS.is_dir() else []
    if len(keys) != 1:
        raise SystemExit(f"Set SCREEN_API_KEY to a CanyonOS API key: {KEYS} holds {len(keys)} saved keys, not exactly one.")
    return keys[0].read_text().strip()


def connect_machine(name):
    """The resume_screen workflow deployed to a machine added with CanyonOS machine_add, from the
    record this computer mirrors for it. The latest deploy of the workflow wins."""
    machines = json.loads((MCP / "machines.json").read_text())["machines"]
    machine = next((m for m in machines if m["name"] == name), None)
    if machine is None:
        raise SystemExit(f"No CanyonOS machine named {name!r}. Known: {', '.join(m['name'] for m in machines) or 'none'}.")
    found = []
    for path in (MCP / "remote" / name / "workflows").glob("*/workflow_group.yaml"):
        record = yaml.safe_load(path.read_text()) or {}
        for key, workflow in (record.get("workflows") or {}).items():
            if key.startswith("resume_screen-"):
                found.append((path.stat().st_mtime, path.parent, record["workflow_group_id"], workflow["workflow_id"]))
    if not found:
        raise SystemExit(f"resume_screen is not deployed to {name}. Deploy the workflow/ folder to it first.")
    _, folder, group_id, workflow_id = max(found)
    key_file = folder / "api_key"
    api_key = key_file.read_text().strip() if key_file.is_file() else ""
    tunnel = Tunnel(machine)
    return CanyonOS(f"{tunnel.url}/{workflow_id}", f"{tunnel.url}/status", api_key, group_id, workflow_id,
                    tunnel=tunnel, destination=name)
