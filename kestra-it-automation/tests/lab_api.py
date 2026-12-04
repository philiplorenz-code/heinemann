"""Small Kestra API client; never prints auth headers, webhook URLs or raw executions."""
import base64
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = "ita.kestra"
API = "/api/v1/main"


def settings():
    return dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines()
                if line and not line.startswith("#"))


def api(method, path, data=None, content_type=None, auth=True):
    env = settings()
    headers = {}
    if auth:
        auth_bytes = base64.b64encode(f"lab@example.invalid:{env['LAB_UI_PASSWORD']}".encode())
        headers["Authorization"] = "Basic " + auth_bytes.decode()
    if content_type:
        headers["Content-Type"] = content_type
    try:
        with urlopen(Request(f"http://127.0.0.1:{env.get('LAB_PORT') or '18080'}{API}{path}", data=data,
                             headers=headers, method=method), timeout=12) as result:
            return result.status, result.read()
    except HTTPError as error:
        return error.code, error.read()


def multipart(fields):
    boundary = "itakestra-lab-form-boundary"
    data = bytearray()
    for key, part in fields.items():
        disposition = f'Content-Disposition: form-data; name="{key}"'
        if isinstance(part, Path):
            disposition += f'; filename="{part.name}"\r\nContent-Type: application/octet-stream'
            value = part.read_bytes()
        else:
            value = part.encode()
        data.extend(f"--{boundary}\r\n{disposition}\r\n\r\n".encode() + value + b"\r\n")
    return bytes(data) + f"--{boundary}--\r\n".encode(), "multipart/form-data; boundary=" + boundary


def ready():
    for _ in range(90):
        try:
            status, _ = api("GET", "/flows/search")
            if status == 200:
                return
            if status in (401, 403):
                raise SystemExit(f"Kestra authentication rejected: HTTP {status}")
        except (URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(2)
    raise SystemExit("Kestra API did not become ready")


def install(replace=False):
    ready()
    for file in ("validate_employee.py", "New-ErpUser.ps1"):
        url = f"/namespaces/{NAMESPACE}/files?" + urlencode({"path": "/" + file})
        source = ROOT / "scripts" / file
        status, current = api("GET", url)
        if status == 200 and current == source.read_bytes():
            continue
        if status != 404 and not (status == 200 and replace):
            raise SystemExit(f"Namespace file not replaced: {file} (HTTP {status})")
        status, _ = api("POST", url, *multipart({"fileContent": source}))
        if not 200 <= status < 300:
            raise SystemExit(f"Namespace upload failed: {file} (HTTP {status})")
    for file in sorted((ROOT / "flows").glob("*.yaml")):
        content = file.read_bytes()
        flow_id = content.decode().splitlines()[0].split(": ", 1)[1]
        url = f"/flows/{NAMESPACE}/{flow_id}"
        status, current = api("GET", url + "?source=true")
        if status == 200 and json.loads(current).get("source", "").strip() == content.decode().strip():
            continue
        if status == 200 and replace:
            status, response = api("PUT", url, content, "application/x-yaml")
        elif status == 404:
            status, response = api("POST", "/flows", content, "application/x-yaml")
        else:
            raise SystemExit(f"Flow not replaced: {flow_id} (HTTP {status})")
        if not 200 <= status < 300:
            # Import response contains only source-controlled data, never rendered secrets.
            raise SystemExit(f"Flow import failed: {flow_id} (HTTP {status}) {response[:2500].decode(errors='replace')}")


def start(flow, inputs, webhook=False):
    path = f"/executions/{NAMESPACE}/{flow}"
    if webhook:
        key = base64.b64decode(settings()["LAB_WEBHOOK_KEY"]).decode()
        path = f"/executions/webhook/{NAMESPACE}/{flow}/{key}"
        status, data = api("POST", path, json.dumps(inputs).encode(), "application/json", auth=False)
    else:
        status, data = api("POST", path, *multipart(inputs))
    if not 200 <= status < 300:
        raise AssertionError(f"execution could not be started (HTTP {status})")
    return json.loads(data)["id"]


def execution(execution_id):
    status, data = api("GET", f"/executions/{execution_id}")
    assert status == 200, status
    return json.loads(data)


def outputs(execution_id):
    status, data = api("GET", f"/outputs/executions/{execution_id}")
    assert status == 200, status
    return json.loads(data)


def wait(execution_id):
    for _ in range(120):
        result = execution(execution_id)
        if result["state"]["current"] in ("SUCCESS", "FAILED", "WARNING", "KILLED", "CANCELLED"):
            return result
        time.sleep(2)
    raise AssertionError("execution did not terminate")


def smoke():
    execution_id = start("first-flow", {"name": "  mAX  "})
    result = wait(execution_id)
    assert result["state"]["current"] == "SUCCESS", f"first-flow {execution_id}: {result['state']['current']}"
    assert outputs(execution_id)["greeting"] == "Hallo Max!", execution_id
    print(f"T03 PASS execution={execution_id} input='  mAX  ' output='Hallo Max!'")


if __name__ == "__main__":
    import sys
    if sys.argv[1] == "install":
        install("--replace" in sys.argv[2:])
    elif sys.argv[1] == "smoke":
        smoke()
