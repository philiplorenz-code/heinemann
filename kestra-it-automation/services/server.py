"""Two small HTTP services on private Docker networks; SQLite volumes hold lab state."""
import json
import os
import re
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from graph import Graph, Problem
from validate_employee import POLICY, alias, normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (system TEXT, id TEXT, data TEXT, PRIMARY KEY(system, id));
CREATE TABLE IF NOT EXISTS memberships (mode TEXT, id TEXT, grp TEXT, PRIMARY KEY(mode, id, grp));
CREATE TABLE IF NOT EXISTS graph_users (tenant TEXT, id TEXT, object_id TEXT, PRIMARY KEY(tenant, id));
CREATE TABLE IF NOT EXISTS faults (system TEXT, id TEXT, remaining INTEGER, hits INTEGER, PRIMARY KEY(system, id));
"""


def stored(db, system, employee):
    row = db.execute("SELECT data FROM accounts WHERE system=? AND id=?", (system, employee)).fetchone()
    return json.loads(row[0]) if row else None


def put_account(db, system, employee):
    key = employee["employeeId"]
    current = stored(db, system, key)
    if current is not None and current != employee:
        raise Problem(409, "employeeId already exists with different data")
    if current is None:
        db.execute("INSERT INTO accounts VALUES(?, ?, ?)", (system, key, json.dumps(employee)))
    return {"ok": True, "created": current is None}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # avoid logging request paths or payloads

    def respond(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.handle_lab()

    def do_PUT(self):
        self.handle_lab()

    def do_POST(self):
        self.handle_lab()

    def handle_lab(self):
        try:
            if self.path == "/health" and self.command == "GET":
                return self.respond(200, {"ok": True, "mode": self.server.mode})
            employee = None
            if self.command in ("PUT", "POST"):
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise Problem(400, "invalid body length")
                employee = normalize(json.loads(self.rfile.read(length)))
            with sqlite3.connect(self.server.db_path, timeout=50) as db:
                if self.server.mode == "legacy":
                    match = re.fullmatch(r"/(erp|orders)/([A-Z][0-9]{3,9})", self.path)
                    if not match:
                        raise Problem(404, "unknown legacy route")
                    system, key = match.groups()
                    if self.command == "GET":
                        result = stored(db, system, key)
                        if result is None:
                            return self.respond(404, {"ok": False, "error": "no account"})
                    elif self.command == "PUT" and key == employee["employeeId"]:
                        db.execute("BEGIN IMMEDIATE")
                        fault = db.execute("SELECT remaining FROM faults WHERE system=? AND id=?", (system, key)).fetchone()
                        if fault and fault[0] != 0:
                            db.execute("UPDATE faults SET hits=hits+1, remaining=CASE WHEN remaining>0 THEN remaining-1 ELSE remaining END WHERE system=? AND id=?", (system, key))
                            db.commit()
                            raise Problem(503, "simulated temporary unavailability")
                        result = put_account(db, system, employee)
                    else:
                        raise Problem(400, "invalid legacy request")
                elif self.command == "POST" and self.path in ("/user", "/group/all", "/group/department", "/verify"):
                    db.execute("BEGIN IMMEDIATE")
                    result = self.identity(db, employee)
                else:
                    raise Problem(404, "unknown identity route")
            self.respond(200, result)
        except (ValueError, TypeError):
            self.respond(200, {"ok": False, "code": 400, "error": "invalid lab input"})
        except Problem as error:
            # Business/config errors are checked by a separate task, outside the HTTP retry.
            self.respond(503 if error.code == 503 else 200,
                         {"ok": False, "code": error.code, "error": error.message})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            print(f"Lab service exception: {type(error).__name__}", file=sys.stderr)
            self.respond(500, {"ok": False, "error": "internal lab error"})

    def identity(self, db, employee):
        key = employee["employeeId"]
        name = alias(employee)
        department = employee["department"]
        groups = ["AllEmployees", department]
        target = "AllEmployees" if self.path == "/group/all" else department
        result = {"ok": True, "mode": self.server.mode, "accountName": name}
        graph = self.server.graph
        if graph is None:
            if self.path == "/user":
                return result | put_account(db, "mock", employee)
            if stored(db, "mock", key) != employee:
                raise Problem(409, "mock identity does not match")
            if self.path.startswith("/group/"):
                db.execute("INSERT OR IGNORE INTO memberships VALUES('mock', ?, ?)", (key, target))
            if self.path == "/verify":
                actual = {row[0] for row in db.execute("SELECT grp FROM memberships WHERE mode='mock' AND id=?", (key,))}
                if not set(groups) <= actual:
                    raise Problem(503, "mock memberships missing")
                result["groups"] = groups
            return result

        token = graph.token()
        row = db.execute("SELECT object_id FROM graph_users WHERE tenant=? AND id=?", (graph.tenant, key)).fetchone()
        if self.path == "/user" and not row:
            if graph.user(token, graph.upn(name)) is not None:
                raise Problem(409, "UPN exists but is not owned by this installation")
            user_id = graph.create_user(token, employee, name)
            db.execute("INSERT INTO graph_users VALUES(?, ?, ?)", (graph.tenant, key, user_id))
            return result | {"created": True}
        if not row:
            raise Problem(409, "no owned Graph account")
        user_id = row[0]
        graph.verify_user(token, employee, name, user_id)
        if self.path.startswith("/group/"):
            graph.ensure_membership(token, target, user_id)
        elif self.path == "/verify":
            if not all(user_id in graph.members(token, graph.groups[group]) for group in groups):
                raise Problem(503, "expected Graph membership is not yet visible")
            result["groups"] = groups
        else:
            result["created"] = False
        return result


if __name__ == "__main__":
    service = sys.argv[1]
    config_path = Path("/config/graph.json")
    graph = Graph(json.loads(config_path.read_text())) if service == "identity" and config_path.exists() else None
    with ThreadingHTTPServer(("0.0.0.0", 8000), Handler) as httpd:
        httpd.graph = graph
        httpd.mode = "graph" if graph else ("mock" if service == "identity" else "legacy")
        httpd.db_path = os.environ.get("LAB_SQLITE", "/data/lab.sqlite")
        with sqlite3.connect(httpd.db_path) as connection:
            connection.executescript(SCHEMA)
        httpd.serve_forever()
