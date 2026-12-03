"""Readable audit details without modifying the original database snapshots."""
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

MISSING = object()
PH = timezone(timedelta(hours=8))
LABELS = {
    "start": "Start date", "end": "End date", "starts_on": "Start date", "ends_on": "End date",
    "format": "File format", "rows": "Record count", "name": "Full name", "number": "Employee number",
    "time_in": "Time In", "time_out": "Time Out", "hired_on": "Date hired", "salary": "Monthly salary",
    "base_pay": "Basic pay", "net": "Take-home pay", "gross": "Gross pay", "active": "Account active",
    "has_photo": "Photo uploaded", "photo": "Profile photo", "shift_id": "Shift ID", "user_id": "User ID",
    "employee_id": "Employee ID", "public_id": "Digital ID link", "csrf_token": "Security token",
    "sss": "SSS", "philhealth": "PhilHealth", "pagibig": "Pag-IBIG", "dtr_snapshot": "Daily time records",
    "late_seconds": "Late duration", "deductible_late_seconds": "Deductible late duration",
}
MONEY = {"salary", "monthly_salary", "base_pay", "net", "gross", "earnings", "non_taxable", "overtime",
         "sss", "philhealth", "pagibig", "tax", "taxable", "other_deductions", "total_deductions",
         "attendance_deduction", "lateness_deduction", "undertime_deduction", "absence_deduction", "unpaid_leave_deduction"}
PRIVATE = {"password", "password_hash", "secret", "secret_key", "token", "csrf_token", "digest"}
VALUES = {"super_admin": "Super Admin", "hr_admin": "HR Admin", "employee": "Employee",
          "semi-monthly": "Semi-monthly", "semi_monthly": "Semi-monthly", "monthly": "Monthly",
          "scheduled_start": "From scheduled start", "after_grace": "After grace period"}


def value_label(value, key):
    if key.lower() in PRIVATE:
        return "Hidden for security" if value is not MISSING and value is not None else "Not set"
    if key in {"photo", "avatar_photo", "public_id"}:
        return "Available" if value is not MISSING and value else "Not set"
    if value is MISSING or value is None or value == "":
        return "Not set"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float, Decimal)):
        if key in MONEY:
            return f"PHP {value:,.2f}"
        if key.endswith("_seconds") and value >= 0:
            minutes, seconds = divmod(int(value), 60)
            return f"{minutes:,} min {seconds} sec"
        return f"{value:,}" if isinstance(value, int) else f"{value:,.4f}".rstrip("0").rstrip(".")
    if isinstance(value, dict):
        return f"{len(value)} field(s)"
    if isinstance(value, list):
        return f"{len(value)} item(s)"
    text = str(value)
    if text.startswith(("data:image/", "media:", "/media/")):
        return "Photo available"
    if text in VALUES:
        return VALUES[text]
    if key == "format":
        return text.upper()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            return date.fromisoformat(text).strftime("%d %b %Y")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", text):
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return moment.replace(tzinfo=moment.tzinfo or timezone.utc).astimezone(PH).strftime("%d %b %Y · %I:%M:%S %p PHT")
    except ValueError:
        pass
    return text


def audit_changes(log):
    has_before, has_after = log.before is not None, log.after is not None
    rows, limited = [], False

    def walk(before, after, path=()):
        nonlocal limited
        if before is MISSING and after is MISSING:
            return
        if before is not MISSING and after is not MISSING and before == after:
            return
        before = MISSING if before is None else before
        after = MISSING if after is None else after
        if len(rows) >= 100:
            limited = True
            return
        key = path[-1] if path else "Details"
        if key.lower() not in PRIVATE and len(path) < 5:
            if (isinstance(before, dict) or isinstance(after, dict)) and (isinstance(before, dict) or before is MISSING) and (isinstance(after, dict) or after is MISSING):
                left, right = before if isinstance(before, dict) else {}, after if isinstance(after, dict) else {}
                for child in dict.fromkeys([*left, *right]):
                    walk(left.get(child, MISSING), right.get(child, MISSING), (*path, str(child)))
                return
            if (isinstance(before, list) or isinstance(after, list)) and (isinstance(before, list) or before is MISSING) and (isinstance(after, list) or after is MISSING):
                left, right = before if isinstance(before, list) else [], after if isinstance(after, list) else []
                for index in range(max(len(left), len(right))):
                    walk(left[index] if index < len(left) else MISSING, right[index] if index < len(right) else MISSING, (*path, f"Item {index+1}"))
                return
        old, new = value_label(before, key), value_label(after, key)
        if key in {"photo", "avatar_photo"} and old == new == "Available":
            old, new = "Previous photo", "Updated photo"
        rows.append({"label": " / ".join(LABELS.get(part, part.replace("_", " ").capitalize()) for part in path) or "Details",
                     "before": old, "after": new})

    walk(log.before if has_before else MISSING, log.after if has_after else MISSING)
    return {"rows": rows, "comparison": has_before and has_after, "previous_only": has_before and not has_after, "limited": limited}
