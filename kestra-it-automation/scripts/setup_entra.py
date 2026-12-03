"""Run only in a dedicated Entra test tenant. Keep the local ownership ledger."""
import argparse
import datetime as dt
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlencode
from uuid import UUID

from validate_employee import POLICY

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / ".lab"
STATE = LAB / "entra-state.json"
CREDENTIAL = LAB / "entra-credential.json"
CONFIG = LAB / "identity" / "graph.json"
GRAPH = "https://graph.microsoft.com/v1.0"
RESOURCE = "00000003-0000-0000-c000-000000000000"
PERMISSIONS = {"User.ReadWrite.All", "GroupMember.ReadWrite.All"}
GROUPS = ("AllEmployees", *POLICY)


class AzFailure(Exception):
    def __init__(self, action, stderr):
        candidates = ("Request_ResourceNotFound", "Authorization_RequestDenied", "Forbidden", "Request_BadRequest")
        self.kind = next((item for item in candidates if item in stderr), "unspecified")
        super().__init__(f"Azure CLI rejected {action} ({self.kind}); check tenant, role and Graph consent.")


def az(*args):
    process = subprocess.run(["az", *args, "--only-show-errors", "-o", "json"], capture_output=True, text=True)
    if process.returncode:
        raise AzFailure(" ".join(args[:2]), process.stderr)
    return json.loads(process.stdout) if process.stdout.strip() else None


def graph(method, path, payload=None, *, missing=False):
    url = GRAPH + path if path.startswith("/") else path
    if not url.startswith(GRAPH + "/"):
        raise ValueError("unexpected Graph URL")
    args = ["rest", "--method", method, "--url", url]
    try:
        if payload is None:
            return az(*args)
        with tempfile.NamedTemporaryFile(mode="w", dir=LAB) as request:
            json.dump(payload, request)
            request.flush()
            return az(*args, "--headers", "Content-Type=application/json", "--body", "@" + request.name)
    except AzFailure as error:
        if missing and error.kind == "Request_ResourceNotFound":
            return None
        raise


def pages(path):
    while path:
        page = graph("GET", path)
        yield from page["value"]
        path = page.get("@odata.nextLink")


def filtered(path, expression, fields):
    return list(pages(path + "?" + urlencode({"$filter": expression, "$select": fields})))


def save(file, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=file.parent, delete=False) as temp:
        json.dump(data, temp, indent=2)
    os.replace(temp.name, file)


def assert_tenant(tenant):
    current = az("account", "show")
    if current["tenantId"] != tenant or current["user"]["type"] != "user":
        raise SystemExit("Azure CLI must be logged in as a user in the explicitly selected test tenant.")


def verify_group(group, name, marker):
    if (group["displayName"] != f"ITA-LAB-{name}" or group["description"] != marker or not group["securityEnabled"]
            or group["mailEnabled"] or group["groupTypes"] or group.get("isAssignableToRole")):
        raise SystemExit("Group ownership/safety check failed; no foreign object will be used.")


def setup(tenant, domain):
    local = ROOT / ".env"
    if not local.is_file() or not CONFIG.parent.is_dir():
        raise SystemExit("Run setup.sh --local first; it installs the default mock lab.")
    if not re.fullmatch(r"[a-z0-9.-]+", domain) or not domain.endswith(".onmicrosoft.com"):
        raise SystemExit("Use the dedicated test tenant's initial *.onmicrosoft.com domain.")
    domains = list(pages("/domains?$select=id,isVerified,isInitial"))
    if not any(d["id"] == domain and d["isVerified"] and d["isInitial"] for d in domains):
        raise SystemExit("The domain is not the verified initial domain of this test tenant.")
    roles = {r["displayName"] for r in pages("/me/transitiveMemberOf/microsoft.graph.directoryRole?$select=displayName")}
    if not {"Global Administrator", "Privileged Role Administrator"} & roles:
        raise SystemExit("Setup requires an active Global Administrator or Privileged Role Administrator for Graph app-role consent.")

    if STATE.exists():
        state = json.loads(STATE.read_text())
        if (state["tenant"], state["domain"]) != (tenant, domain):
            raise SystemExit("Local ledger points to a different tenant/domain.")
    else:
        if CONFIG.exists() or CREDENTIAL.exists():
            raise SystemExit("Existing credentials without ownership ledger; refusing to overwrite them.")
        state = {"tenant": tenant, "domain": domain, "lab": secrets.token_hex(6), "groups": {}}
        save(STATE, state)

    marker = "ITA Kestra test lab " + state["lab"]
    display_name = "ITA-Kestra-Lab-" + state["lab"]
    resource, = filtered("/servicePrincipals", f"appId eq '{RESOURCE}'", "id,appRoles")
    roles = {r["value"]: r["id"] for r in resource["appRoles"]
             if r["value"] in PERMISSIONS and r["isEnabled"] and "Application" in r["allowedMemberTypes"]}
    if set(roles) != PERMISSIONS:
        raise SystemExit("Expected Graph application roles not found.")
    required = [{"resourceAppId": RESOURCE, "resourceAccess": [{"id": id_, "type": "Role"} for id_ in roles.values()]}]

    if "app" not in state:
        if filtered("/applications", f"displayName eq '{display_name}'", "id"):
            raise SystemExit("Unrecorded application name collision. Do not adopt a foreign app.")
        app = graph("POST", "/applications", {"displayName": display_name, "signInAudience": "AzureADMyOrg",
                                                  "requiredResourceAccess": required, "notes": marker})
        state.update(app=app["id"], client=app["appId"])
        save(STATE, state)
    app = graph("GET", f"/applications/{state['app']}?$select=appId,displayName,notes,requiredResourceAccess")
    if (app["notes"], app["displayName"], app["appId"]) != (marker, display_name, state["client"]):
        raise SystemExit("App ownership check failed.")
    declared = {(r["resourceAppId"], p["id"], p["type"]) for r in app["requiredResourceAccess"] for p in r["resourceAccess"]}
    if declared != {(RESOURCE, id_, "Role") for id_ in roles.values()}:
        raise SystemExit("App permission declaration changed; refusing automatic consent.")

    if "principal" not in state:
        principal = graph("POST", "/servicePrincipals", {"appId": state["client"]})
        state["principal"] = principal["id"]
        save(STATE, state)
    principal = graph("GET", f"/servicePrincipals/{state['principal']}?$select=id,appId,appOwnerOrganizationId")
    if (principal["appId"], principal["appOwnerOrganizationId"]) != (state["client"], tenant):
        raise SystemExit("Service principal ownership check failed.")
    assignments = f"/servicePrincipals/{state['principal']}/appRoleAssignments"
    granted = {(r["resourceId"], r["appRoleId"]) for r in pages(assignments)}
    desired = {(resource["id"], id_) for id_ in roles.values()}
    if granted - desired:
        raise SystemExit("Unexpected existing app-role grants; revoke them before continuing.")
    for resource_id, app_role in sorted(desired - granted):
        try:
            graph("POST", assignments, {"principalId": state["principal"], "resourceId": resource_id, "appRoleId": app_role})
        except AzFailure:
            raise SystemExit("Admin consent could not be assigned by Azure CLI. In Entra → App registrations → lab app → API permissions, grant admin consent for the two declared roles and rerun.") from None

    fields = "id,displayName,description,securityEnabled,mailEnabled,groupTypes,isAssignableToRole"
    for name in GROUPS:
        if name not in state["groups"]:
            if filtered("/groups", f"displayName eq 'ITA-LAB-{name}'", "id"):
                raise SystemExit("A lab group name is already in use but not in this installation's ledger.")
            group = graph("POST", "/groups", {"displayName": f"ITA-LAB-{name}", "description": marker,
                                                 "securityEnabled": True, "mailEnabled": False, "groupTypes": [],
                                                 "mailNickname": f"ita-kestra-{state['lab']}-{name.lower()}"})
            state["groups"][name] = group["id"]
            save(STATE, state)
        group = graph("GET", f"/groups/{state['groups'][name]}?$select={fields}")
        verify_group(group, name, marker)

    if CREDENTIAL.exists():
        credential = json.loads(CREDENTIAL.read_text())
        if credential["app"] != state["app"] or dt.datetime.fromisoformat(credential["expiry"]) <= dt.datetime.now(dt.timezone.utc):
            raise SystemExit("Existing credential is expired or mismatched. Revoke it in Entra before removing the local credential and rerunning.")
    else:
        expiry = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)).isoformat(timespec="seconds")
        password = graph("POST", f"/applications/{state['app']}/addPassword", {
            "passwordCredential": {"displayName": marker, "endDateTime": expiry},
        })
        credential = {"app": state["app"], "secret": password["secretText"], "expiry": expiry}
        save(CREDENTIAL, credential)

    config = {"tenant": tenant, "domain": domain, "client": state["client"], "secret": credential["secret"], "groups": state["groups"]}
    import sys
    sys.path.insert(0, str(ROOT / "services"))
    from graph import Graph, Problem
    broker = Graph(config)
    for attempt in range(8):
        try:
            token = broker.token()
            broker.call(token, "GET", "/users?$top=1&$select=id")
            for group in config["groups"].values():
                broker.call(token, "GET", f"/groups/{group}/members?$top=1&$select=id")
            break
        except Problem as error:
            if attempt == 7:
                raise SystemExit(f"App-only Graph check did not succeed: {error.message}") from None
            time.sleep(5)
    save(CONFIG, config)
    print("Graph app-only read checks passed. Restart identity explicitly to switch from mock to graph.")


def ledger():
    sql = "SELECT id,object_id FROM graph_users WHERE tenant=? ORDER BY id"
    code = "import json,sqlite3,sys; db=sqlite3.connect('/data/lab.sqlite'); print(json.dumps(db.execute(sys.argv[1], (sys.argv[2],)).fetchall()))"
    result = subprocess.run(["docker", "compose", "exec", "-T", "identity", "python", "-c", code, sql,
                             json.loads(STATE.read_text())["tenant"]], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit("The identity container and original ownership volume must be available.")
    return json.loads(result.stdout)


def recorded_user(state, employee, id_, *, missing=False):
    user = graph("GET", f"/users/{UUID(id_)}?$select=employeeId,userPrincipalName,department,accountEnabled", missing=missing)
    if user is None:
        return None
    expected = f"ita-kestra-{employee.lower()}@{state['domain']}"
    if user["employeeId"] != employee or user["userPrincipalName"] != expected or user["accountEnabled"]:
        raise SystemExit("Ownership/safety check failed for a recorded user.")
    return user


def inspect(tenant):
    state = json.loads(STATE.read_text())
    if tenant != state["tenant"]:
        raise SystemExit("Tenant doesn't match the ledger.")
    memberships = {name: {m["id"] for m in pages(f"/groups/{UUID(id_)}/members?$select=id")}
                   for name, id_ in state["groups"].items()}
    count = 0
    for employee, id_ in ledger():
        user = recorded_user(state, employee, id_)
        actual = sorted(name for name, members in memberships.items() if id_ in members)
        if actual != sorted(["AllEmployees", user["department"]]):
            raise SystemExit("Independent Graph check found unexpected memberships.")
        print(f"Graph verified employee={employee} department={user['department']} groups={','.join(actual)} disabled=true")
        count += 1
    print(f"Graph independently verified {count} test account(s) using Azure CLI.")


def cleanup(tenant, execute):
    state = json.loads(STATE.read_text())
    if tenant != state["tenant"]:
        raise SystemExit("Tenant doesn't match the cleanup ledger.")
    marker = "ITA Kestra test lab " + state["lab"]
    objects = []
    for employee, id_ in ledger():
        if recorded_user(state, employee, id_, missing=True):
            objects.append(f"/users/{UUID(id_)}")
    for name, id_ in state["groups"].items():
        group = graph("GET", f"/groups/{UUID(id_)}?$select=id,displayName,description,securityEnabled,mailEnabled,groupTypes,isAssignableToRole", missing=True)
        if group:
            verify_group(group, name, marker)
            known_ids = {id_.rsplit("/", 1)[-1] for id_ in objects if id_.startswith("/users/")}
            if any(member["id"] not in known_ids for member in pages(f"/groups/{UUID(id_)}/members?$select=id")):
                raise SystemExit("A lab group contains an unrecorded member; refusing cleanup.")
            objects.append(f"/groups/{UUID(id_)}")
    if state.get("principal"):
        endpoint = f"/servicePrincipals/{UUID(state['principal'])}"
        principal = graph("GET", endpoint + "?$select=appId,appOwnerOrganizationId", missing=True)
        if principal:
            if (principal["appId"], principal["appOwnerOrganizationId"]) != (state["client"], tenant):
                raise SystemExit("Ownership check failed for service principal.")
            objects.append(endpoint)
    if state.get("app"):
        endpoint = f"/applications/{UUID(state['app'])}"
        app = graph("GET", endpoint + "?$select=notes,appId", missing=True)
        if app:
            if (app["notes"], app["appId"]) != (marker, state["client"]):
                raise SystemExit("Ownership check failed for app.")
            objects.append(endpoint)
    if not execute:
        print(f"Dry run: {len(objects)} recorded, ownership-checked lab objects. No deletions.")
        return
    # Require Kestra stopped so it cannot create an account during deletion. Identity is needed for the ledger.
    output = subprocess.check_output(["docker", "compose", "ps", "-q", "--status", "running", "kestra"], text=True)
    if output.strip():
        raise SystemExit("Stop Kestra with docker compose stop kestra before applying cleanup.")
    for endpoint in objects:
        graph("DELETE", endpoint, missing=True)
    CONFIG.unlink(missing_ok=True)
    CREDENTIAL.unlink(missing_ok=True)
    STATE.rename(STATE.with_suffix(".cleaned.json"))
    print(f"Deleted {len(objects)} recorded lab objects. Use fresh named volumes before a new live setup.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "inspect", "cleanup"])
    parser.add_argument("--tenant", type=lambda s: str(UUID(s)), required=True)
    parser.add_argument("--domain")
    parser.add_argument("--apply", action="store_true", help="explicitly grant lab permissions or apply cleanup")
    args = parser.parse_args()
    if args.action == "setup" and (not args.apply or not args.domain):
        parser.error("setup needs --domain and explicit --apply")
    for file in (STATE, CONFIG, CREDENTIAL):
        if subprocess.run(["git", "check-ignore", "-q", str(file)]).returncode != 0:
            raise SystemExit("Private state paths are not ignored by Git.")
    assert_tenant(args.tenant)
    if args.action == "setup":
        setup(args.tenant, args.domain.lower())
    elif args.action == "inspect":
        inspect(args.tenant)
    else:
        cleanup(args.tenant, args.apply)


if __name__ == "__main__":
    try:
        main()
    except (AzFailure, OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
