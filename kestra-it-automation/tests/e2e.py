"""Mock and opt-in live tests. Reports contain synthetic references only."""
import argparse
import base64
import json
import re
import secrets
import subprocess

from lab_api import ROOT, api, execution, outputs, ready, settings, start, wait


def compose(*args):
    p = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True)
    if p.returncode:
        raise AssertionError(f"docker compose {args[0]} failed")
    return p.stdout


def sql(service, query, *params):
    code = ("import json,sqlite3,sys; db=sqlite3.connect('/data/lab.sqlite'); "
            "rows=db.execute(sys.argv[1], sys.argv[2:]).fetchall(); db.commit(); print(json.dumps(rows))")
    return json.loads(compose("exec", "-T", service, "python", "-c", code, query, *params))


def health(service):
    raw = compose("exec", "-T", service, "python", "-c",
                  "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health').read().decode())")
    return json.loads(raw)["mode"]


def state(employee_id, mode):
    apps = sql("legacy", "SELECT system FROM accounts WHERE id=? ORDER BY system", employee_id)
    accounts = sql("identity", "SELECT mode FROM memberships WHERE id=? ORDER BY grp", employee_id)
    assert all(row == ["mock"] for row in accounts)
    groups = sql("identity", "SELECT grp FROM memberships WHERE id=? ORDER BY grp", employee_id)
    users = (sql("identity", "SELECT COUNT(*) FROM accounts WHERE system='mock' AND id=?", employee_id)
             if mode == "mock" else sql("identity", "SELECT COUNT(*) FROM graph_users WHERE id=?", employee_id))
    return users[0][0], [row[0] for row in groups], [row[0] for row in apps]


def assert_state(employee, mode, apps, *, absent=False):
    current = state(employee["employeeId"], mode)
    groups = [] if absent or mode == "graph" else sorted(["AllEmployees", employee["department"]])
    assert current == (0 if absent else 1, groups, apps), current
    return current


def fault(employee, count):
    sql("legacy", "INSERT OR REPLACE INTO faults VALUES('orders', ?, ?, 0)", employee["employeeId"], str(count))


def faults(employee):
    return sql("legacy", "SELECT hits FROM faults WHERE system='orders' AND id=?", employee["employeeId"])[0][0]


def run(flow_inputs, expected, *, webhook=False):
    execution_id = start("onboarding", flow_inputs, webhook)
    row = wait(execution_id)
    state_ = row["state"]["current"]
    assert state_ == expected, f"execution={execution_id} actual={state_} expected={expected}; tasks: " + str(
        [(t["taskId"], t["state"]["current"]) for t in row.get("taskRunList", [])])
    if expected == "FAILED":
        status, logs = api("GET", "/logs/" + execution_id)
        assert status == 200 and b"Failed to render output values" not in logs, execution_id
    return row


def tested(case, employee, row, detail):
    print(f"{case} PASS execution={row['id']} employee={employee['employeeId']} dept={employee['department']} {detail}", flush=True)


def security(rows):
    env = settings()
    needles = [env[key].encode() for key in ("LAB_DB_PASSWORD", "LAB_UI_PASSWORD", "LAB_WEBHOOK_KEY")]
    needles.append(base64.b64decode(env["LAB_WEBHOOK_KEY"]))
    config = ROOT / ".lab/identity/graph.json"
    if config.exists():
        graph = json.loads(config.read_text())
        needles.extend([graph[key].encode() for key in ("tenant", "secret", "domain")])
    sources = [("execution", json.dumps(row).encode()) for row in rows]
    for row in rows:
        status, data = api("GET", "/logs/" + row["id"])
        assert status == 200, f"execution logs unavailable: HTTP {status}"
        sources.append(("execution logs", data))
        sources.append(("flow outputs", json.dumps(outputs(row["id"])).encode()))
        for task in row.get("taskRunList", []):
            status, data = api("GET", f"/outputs/tasks/{row['id']}/{task['id']}")
            assert status == 200, f"task outputs unavailable: HTTP {status}"
            sources.append(("task outputs", data))
    sources.append(("container logs", compose("logs", "--no-color", "kestra", "identity", "legacy").encode()))
    for name, source in sources:
        assert not any(value in source for value in needles), f"private value found in {name} (not printed)"
        assert not re.search(rb'eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}', source), f"JWT pattern in {name}"
        assert not re.search(rb'"(?:access_token|passwordProfile|client_secret)"\s*:', source), f"sensitive key in {name}"
    print(f"T13 runtime PASS inspected {len(rows)} execution records and logs plus service logs; no matches", flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["mock", "graph"], default="mock")
    p.add_argument("--batch", type=int, default=None, help="new 5-digit batch number for reproducibility")
    args = p.parse_args()
    mode = args.mode
    assert health("identity") == mode, "identity mode mismatch; no test writes attempted"
    assert health("legacy") == "legacy"
    ready()
    batch = args.batch if args.batch is not None else 10000 + secrets.randbelow(90000)
    if not 10000 <= batch <= 99999:
        p.error("batch must be a 5-digit number")
    prefix = "G" if mode == "graph" else "M"

    def employee(number, department="Sales"):
        return dict(employeeId=f"{prefix}{batch}{number}", firstName="Max", lastName="Berger",
                    department=department, usageLocation="DE")

    print(f"E2E mode={mode} batch={batch}", flush=True)
    rows = []
    for number, dept, apps in ((1, "IT", []), (2, "Finance", ["erp"]), (3, "Sales", ["erp", "orders"])):
        person = employee(number, dept)
        assert_state(person, mode, [], absent=True)
        row = run(person, "SUCCESS")
        rows.append(row)
        result = outputs(row["id"])["result"]
        if isinstance(result, str):
            result = json.loads(result)
        assert result == {"mode": mode, "account": "ita-kestra-" + person["employeeId"].lower(),
                          "groups": ["AllEmployees", dept], "erpVerified": "erp" in apps,
                          "ordersVerified": "orders" in apps}, result
        actual = assert_state(person, mode, apps)
        tested(f"T0{number + 4}", person, row, f"identity={actual[0]} groups={actual[1]} legacy={actual[2]}")

    if mode == "mock":
        invalid = employee(4) | {"usageLocation": "D3"}
        row = run(invalid, "FAILED")
        rows.append(row)
        assert_state(invalid, mode, [], absent=True)
        tested("T04", invalid, row, "invalid usageLocation D3; no writes")

        temp = employee(5)
        # Apache HttpClient handles a first 503 inside one Kestra task attempt.
        # Two 503 responses are needed to exercise the task retry itself.
        fault(temp, 2)
        row = run(temp, "SUCCESS")
        rows.append(row)
        assert_state(temp, mode, ["erp", "orders"])
        attempt = next(t for t in row["taskRunList"] if t["taskId"] == "ensure_orders")
        assert len(attempt["attempts"]) == 2 and faults(temp) == 2, "expected one failed task attempt followed by success"
        tested("T08", temp, row, "orders HTTP 503=2 task-attempts=2; verified ERP+Orders")

        permanent = employee(6)
        fault(permanent, -1)
        row = run(permanent, "FAILED")
        rows.append(row)
        assert_state(permanent, mode, ["erp"])
        attempt = next(t for t in row["taskRunList"] if t["taskId"] == "ensure_orders")
        assert len(attempt["attempts"]) == 3 and faults(permanent) == 6, "expected three failed task attempts"
        assert any(t["taskId"] == "report_partial_state" for t in row["taskRunList"])
        tested("T09", permanent, row, "orders HTTP 503=6 task-attempts=3; identity+ERP persisted, orders absent; error handler ran")
        fault(permanent, 0)
        rerun = run(permanent, "SUCCESS")
        rows.append(rerun)
        assert rerun["id"] != row["id"]
        assert_state(permanent, mode, ["erp", "orders"])
        tested("T10", permanent, rerun, "fresh execution; one identity, two memberships, one ERP, one Orders")

        person = employee(7)
        row = run(person, "SUCCESS", webhook=True)
        rows.append(row)
        assert_state(person, mode, ["erp", "orders"])
        tested("T11", person, row, "JSON POST through webhook, target state verified")

        compose("restart", "postgres", "legacy", "identity", "kestra")
        ready()
        assert execution(row["id"])["state"]["current"] == "SUCCESS"
        assert_state(person, mode, ["erp", "orders"])
        for name in ("validate_employee.py", "New-ErpUser.ps1"):
            status, content = api("GET", f"/namespaces/ita.kestra/files?path=/{name}")
            assert status == 200 and content == (ROOT / "scripts" / name).read_bytes()
        tested("T12", person, row, "after restart: execution, scripts and target data still present")
    security(rows)


if __name__ == "__main__":
    main()
