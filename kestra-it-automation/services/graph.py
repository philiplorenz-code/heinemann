"""The narrow Graph adapter. Graph credentials and raw responses never leave it."""
import json
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

GRAPH = "https://graph.microsoft.com/v1.0"


class Problem(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Graph:
    def __init__(self, config):
        self.config = config
        self.tenant = str(UUID(config["tenant"]))
        self.groups = {name: str(UUID(value)) for name, value in config["groups"].items()}
        self.opener = build_opener(NoRedirect())

    def send(self, request, *, missing=False, token=False, duplicate=False):
        for attempt in range(2):
            try:
                with self.opener.open(request, timeout=8) as response:
                    return json.load(response) if response.status != 204 else None
            except HTTPError as error:
                status = error.code
                if status == 404 and missing:
                    return None
                if duplicate and status == 400:
                    message = json.load(error).get("error", {}).get("message", "").lower()
                    if "already exist" in message:
                        return None  # only accepted after a separate membership check
                delay = error.headers.get("Retry-After", "2")
                if status == 429:
                    if attempt == 0 and delay.isdigit() and int(delay) <= 6:
                        time.sleep(int(delay))
                        continue
                    # Do not let a shorter Kestra retry violate a longer Graph Retry-After.
                    raise Problem(429, "Graph throttled; wait for Retry-After before a new execution") from None
                if status in (500, 502, 503, 504):
                    raise Problem(503, "temporary Graph or token service error") from None
                raise Problem(status if status in (400, 401, 403, 404, 409) else 502,
                              f"{'OAuth' if token else 'Graph'} rejected request (HTTP {status})") from None
            except (URLError, TimeoutError):
                raise Problem(503, "Graph or token service unavailable") from None

    def token(self):
        form = urlencode({"grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default",
                          "client_id": self.config["client"], "client_secret": self.config["secret"]})
        url = f"https://login.microsoftonline.com/{self.tenant}/oauth2/v2.0/token"
        return self.send(Request(url, data=form.encode()), token=True)["access_token"]

    def call(self, token, method, path, payload=None, **options):
        url = GRAPH + path if path.startswith("/") else path
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "graph.microsoft.com" or not parts.path.startswith("/v1.0/"):
            raise Problem(502, "unexpected Graph URL")
        request = Request(url, method=method, data=json.dumps(payload).encode() if payload else None,
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        return self.send(request, **options)

    def upn(self, name):
        return name + "@" + self.config["domain"]

    def user(self, token, id_or_upn):
        return self.call(token, "GET", f"/users/{quote(id_or_upn, safe='')}"
                         "?$select=id,userPrincipalName,employeeId,givenName,surname,department,usageLocation,accountEnabled",
                         missing=True)

    def create_user(self, token, employee, name):
        return self.call(token, "POST", "/users", {
            "accountEnabled": False, "displayName": f"ITA Lab {employee['firstName']} {employee['lastName']}",
            "mailNickname": name, "userPrincipalName": self.upn(name),
            "employeeId": employee["employeeId"], "givenName": employee["firstName"],
            "surname": employee["lastName"], "department": employee["department"],
            "usageLocation": employee["usageLocation"],
            "passwordProfile": {"password": "Aa9!" + secrets.token_urlsafe(28), "forceChangePasswordNextSignIn": True},
        })["id"]

    def verify_user(self, token, employee, name, user_id):
        user = self.user(token, user_id)
        if not user:
            raise Problem(503, "owned test user is not yet visible; do not recreate it")
        expected = {"employeeId": employee["employeeId"], "givenName": employee["firstName"],
                    "surname": employee["lastName"], "department": employee["department"],
                    "usageLocation": employee["usageLocation"], "accountEnabled": False,
                    "userPrincipalName": self.upn(name)}
        if user["id"] != user_id or any(user.get(key) != value for key, value in expected.items()):
            raise Problem(409, "owned test user differs from requested identity")

    def members(self, token, group_id):
        path = f"/groups/{group_id}/members?$select=id"
        while path:
            page = self.call(token, "GET", path)
            yield from (item["id"] for item in page["value"])
            path = page.get("@odata.nextLink")

    def ensure_membership(self, token, group, user_id):
        group_id = self.groups[group]
        if user_id not in self.members(token, group_id):
            try:
                self.call(token, "POST", f"/groups/{group_id}/members/$ref", {
                    "@odata.id": f"{GRAPH}/directoryObjects/{user_id}",
                }, duplicate=True)
            except Problem as error:
                if error.code == 404:
                    raise Problem(503, "new user not yet visible for membership") from None
                raise
