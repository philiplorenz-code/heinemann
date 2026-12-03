"""Canonical employee data and the one department-to-resources policy."""
import json
import os
import re
import unicodedata

POLICY = {
    "IT": (False, False),
    "Finance": (True, False),
    "Sales": (True, True),
}


def normalize(data):
    try:
        employee_id = data["employeeId"].strip().upper()
        if not re.fullmatch(r"[A-Z][0-9]{3,9}", employee_id):
            raise ValueError("employeeId: one letter and 3–9 digits required")
        department = next(d for d in POLICY if d.lower() == data["department"].strip().lower())
        location = data["usageLocation"].strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", location):
            raise ValueError("usageLocation: two-letter country code required")
        names = {}
        for key in ("firstName", "lastName"):
            name = unicodedata.normalize("NFC", " ".join(data[key].strip().split()))
            if not 1 <= len(name) <= 50 or not name[0].isalpha() or not all(c.isalpha() or c in " '-’" for c in name):
                raise ValueError(f"{key}: invalid name")
            names[key] = name
    except (KeyError, AttributeError, TypeError, StopIteration):
        raise ValueError("missing employee field or unknown department") from None
    return dict(employeeId=employee_id, department=department, usageLocation=location, **names)


def alias(employee):
    return f"ita-kestra-{employee['employeeId'].lower()}"


if __name__ == "__main__":
    try:
        employee = normalize({key: os.environ[key] for key in
                              ("employeeId", "department", "usageLocation", "firstName", "lastName")})
    except (ValueError, KeyError) as error:
        raise SystemExit(f"Invalid employee input: {error}") from None
    erp, orders = POLICY[employee["department"]]
    print("::" + json.dumps({"outputs": {
        "employee": employee, "accountName": alias(employee), "erp": erp, "orders": orders,
    }}) + "::")
