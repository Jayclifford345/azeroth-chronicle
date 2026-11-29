"""Local companion configuration. Cloud write tokens never leave this module via the UI."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CLOUD = ROOT / "cloud"
ENV = Path(os.environ.get("AZEROTH_CHRONICLE_CLOUD_ENV", CLOUD / ".env")).expanduser().resolve()
FIELDS = {"otlp_url": "ALLOYROUTE_OTLP_ENDPOINT", "otlp_user": "ALLOYROUTE_OTLP_USER",
          "stack_url": "ALLOYROUTE_STACK_URL"}
LEGACY_FIELDS = {"GRAFANA_CLOUD_LOKI_URL", "GRAFANA_CLOUD_LOKI_USER", "ALLOYROUTE_LOKI_TOKEN"}


def save_private(path, body):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        handle.write(body)
    os.replace(handle.name, path)


def load_settings(folder, client):
    path = folder / ".companion.json"
    config = {"mode": "real", "client": str(client), "interval": 5}
    if path.exists():
        config.update(json.loads(path.read_text()))
    return config


def env_line(line):
    """Parse KEY=value as Compose does for simple values: optional export prefix and matching quotes."""
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    key, _, value = line.partition("=")
    key = key.strip()
    if key.startswith("export "):
        key = key[len("export "):].strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return key, value


def read_env():
    if not ENV.exists():
        return {}
    return dict(item for item in map(env_line, ENV.read_text().splitlines()) if item)


def public_cloud():
    env = read_env()
    return {**{k: env.get(v, "") for k, v in FIELDS.items()},
            "otlp_token_set": bool(env.get("ALLOYROUTE_OTLP_TOKEN"))}


def https_url(value):
    u = urlsplit(value)
    if (u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment
            or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9/_.-]*)?", value)):
        raise ValueError("Enter an HTTPS URL without credentials, query parameters or fragments.")
    return value.rstrip("/")


def configure_cloud(data):
    env = read_env()
    updates = {}
    for key, var in FIELDS.items():
        value = data.get(key, "").strip()
        if key.endswith("_url"):
            value = https_url(value)
        elif not value.isdecimal():
            raise ValueError("Enter the numeric Cloud instance IDs.")
        updates[var] = value
    token = data.get("otlp_token", "").strip()
    if not token and any(updates[FIELDS[k]] != env.get(FIELDS[k]) for k in ("otlp_url", "otlp_user")):
        raise ValueError("Enter a new token when changing its destination or instance ID.")
    token = token or env.get("ALLOYROUTE_OTLP_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9._=+/-]+", token):
        raise ValueError("Enter the Cloud telemetry write token.")
    updates["ALLOYROUTE_OTLP_TOKEN"] = token
    # Keep unrelated Compose settings and comments intact.
    lines = ENV.read_text().splitlines() if ENV.exists() else []
    replaced = updates.keys() | LEGACY_FIELDS
    lines = [line for line in lines if (env_line(line) or ("",))[0] not in replaced]
    lines.extend(f"{key}={value}" for key, value in updates.items())
    save_private(ENV, "\n".join(lines) + "\n")


RETRY_NOW = "retry-now"  # Read and removed by export_signals.scan in the collector.


def request_retry(folder):
    """Ask the exporter to resend waiting batches on its next pass instead of after its backoff."""
    state = folder / ".delivery"
    state.mkdir(mode=0o700, exist_ok=True)
    (state / RETRY_NOW).touch()


def start_collector(folder):
    if not ENV.exists():
        raise ValueError("Save Cloud settings before starting the collector.")
    docker = shutil.which("docker")
    if not docker:
        raise ValueError("Install and start Docker to run the collector.")
    # Create the state folder as this user so the unprivileged exporter can write to it.
    request_retry(folder)
    cmd = [docker, "compose", "-p", "wow-route-cloud", "--env-file", str(ENV),
           "-f", str(CLOUD / "docker-compose.yml"), "up", "-d", "--build"]
    env = {**os.environ, "ALLOYROUTE_EXPORT_DIR": str(folder), "AZEROTH_CHRONICLE_CLOUD_ENV": str(ENV),
           "CHRONICLE_UID": str(os.getuid()), "CHRONICLE_GID": str(os.getgid())}
    proc = subprocess.run(cmd, capture_output=True, timeout=180, env=env)
    if proc.returncode:
        raise ValueError("Docker could not start the collector. Check that Docker is running and the ports are free.")


CLOUD_ERRORS = {401: "Token or instance ID rejected.", 403: "The token lacks {signal}:write for this stack.",
                404: "Endpoint not found. Check that it ends in /otlp."}


def test_cloud(opener=urlopen):
    """Send an empty batch of each signal straight to the saved Cloud endpoint. Nothing is stored."""
    env = read_env()
    endpoint, user, token = (env.get(k, "") for k in ("ALLOYROUTE_OTLP_ENDPOINT", "ALLOYROUTE_OTLP_USER",
                                                       "ALLOYROUTE_OTLP_TOKEN"))
    if not (endpoint and user and token):
        raise ValueError("Save Cloud settings before testing the connection.")
    endpoint = https_url(endpoint)
    auth = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    results = []
    for signal, body in (("logs", {"resourceLogs": []}), ("metrics", {"resourceMetrics": []}),
                         ("traces", {"resourceSpans": []})):
        request = Request(f"{endpoint}/v1/{signal}", data=json.dumps(body).encode(), method="POST",
                          headers={"Content-Type": "application/json", "Authorization": auth})
        try:
            with opener(request, timeout=10) as reply:
                ok, detail = True, f"Accepted (HTTP {reply.status})."
        except HTTPError as exc:
            # A 400 is a refusal of the empty batch after the credentials were checked.
            ok = exc.code == 400
            detail = ("Credentials accepted." if ok else
                      CLOUD_ERRORS.get(exc.code, f"HTTP {exc.code}.").format(signal=signal))
        except (URLError, OSError) as exc:
            ok, detail = False, f"Unreachable: {getattr(exc, 'reason', exc)}."
        results.append({"signal": signal, "ok": ok, "detail": detail})
    return {"ok": all(r["ok"] for r in results), "results": results}
