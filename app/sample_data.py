"""Explicit, repeatable seed operations; never identify real employees by name alone."""
from datetime import date
from decimal import Decimal

import click
from sqlalchemy import select

from . import db
from .models import AuditLog, DefaultShiftHistory, Employee, Setting, Shift
from .services import local_date

SAMPLE_NAMES = (
    "Rusty Cortez Lopez",
    "Ervin Hienz Peralta Cangco",
    "John Robert Dacapias Maravilla",
    "Cedric Johanns Carreon Sorrera",
    "Katerina Dawn Palisoc Loresco",
)
REGISTRY_KEY = "official_sample_employees_v1"
LEGACY_NAMES = ("Isabella Reyes", "Gabriel Cruz", "Sofia Garcia", "Ethan Mendoza", "Olivia Ramos")


def seed_employees(existing_rusty=None, adopt_legacy=False, hired_on=None, salary=Decimal("30000"), *, commit=True):
    registry = db.session.scalar(select(Setting).where(Setting.key == REGISTRY_KEY).with_for_update())
    mapping = dict((registry.value if registry else {}).get("employees", {}))
    shift = db.session.scalar(select(Shift).where(Shift.name == "Morning").order_by(Shift.id))
    if shift is None:
        raise ValueError("Create the Morning shift before seeding employee records.")
    if existing_rusty:
        rusty = db.session.scalar(select(Employee).where(Employee.number == existing_rusty).with_for_update())
        registered_rusty = rusty is not None and mapping.get("1") == rusty.id
        if not rusty or (not registered_rusty and rusty.name not in {"Rusty Lopez", SAMPLE_NAMES[0]}) or (rusty.user and rusty.user.role != "employee"):
            raise ValueError("The selected Rusty record could not be safely identified; no records were changed.")
        if "1" in mapping and mapping["1"] != rusty.id:
            raise ValueError("A different Rusty record is already registered; no records were changed.")
        mapping["1"] = rusty.id
    created = updated = 0
    for index, name in enumerate(SAMPLE_NAMES, 1):
        key = str(index)
        employee = db.session.get(Employee, mapping[key]) if key in mapping else None
        if key in mapping and employee is None:
            raise ValueError("A registered employee is missing. Review the seed registry before continuing.")
        if employee is None and adopt_legacy:
            old_name = LEGACY_NAMES[index - 1]
            old_email = "employee@workforce.com" if index == 1 else old_name.lower().replace(" ", ".") + "@workforce.com"
            employee = db.session.scalar(select(Employee).where(Employee.number == f"WF-{index:04}",
                Employee.name == old_name, Employee.email == old_email).with_for_update())
        if employee is None:
            number, email = f"WF-SAMPLE-{index:03}", f"workforce.employee{index}@example.com"
            collision = db.session.scalar(select(Employee).where((Employee.number == number) | (Employee.email == email)))
            if collision:
                raise ValueError("A reserved seed number or email is already in use. Existing records were preserved.")
            employee = Employee(number=number, name=name, email=email, department="Operations", position="Staff",
                status="Active", employment_type="Full-time", hired_on=hired_on or local_date(), salary=salary, shift=shift)
            db.session.add(employee)
            db.session.flush()
            db.session.add(DefaultShiftHistory(employee_id=employee.id, shift_id=shift.id,
                effective_from=date(1000, 1, 1), reason="Initial default shift"))
            created += 1
        # Verified HR name parts take precedence over the initial sample label.
        # Re-seeding must not desynchronize name/full_name or the linked login.
        elif not employee.has_structured_name and employee.name != name:
            previous = employee.name
            employee.name = name
            db.session.add(AuditLog(action="Employee name updated", entity=f"Employee {employee.number}",
                before={"name": previous}, after={"name": name}, reason="Explicit official sample employee seed update."))
            updated += 1
        if employee.user and employee.user.role == "employee":
            employee.user.name = employee.name
        mapping[key] = employee.id
    if registry is None:
        registry = Setting(key=REGISTRY_KEY)
        db.session.add(registry)
    registry.value = {"employees": mapping}
    if commit:
        db.session.commit()
    else:
        db.session.flush()
    return {"created": created, "updated": updated, "ids": list(mapping.values())}


def register_sample_commands(app):
    @app.cli.command("seed-employees")
    @click.option("--existing-rusty", help="Explicitly adopt Rusty's existing employee number, preserving its ID and account.")
    @click.option("--adopt-legacy", is_flag=True, help="Adopt only the five exact legacy sample number/name/email signatures.")
    @click.option("--hired-on", type=click.DateTime(formats=["%Y-%m-%d"]))
    @click.option("--salary", type=click.FloatRange(min=1, max=10000000), default=30000, show_default=True)
    def seed_command(existing_rusty, adopt_legacy, hired_on, salary):
        """Create the five official sample records; never reset passwords or financial records."""
        try:
            result = seed_employees(existing_rusty, adopt_legacy, hired_on.date() if hired_on else None, Decimal(str(salary)))
        except ValueError as error:
            db.session.rollback()
            raise click.ClickException(str(error)) from None
        click.echo(f"Employees ready: 5; created {result['created']}; names updated {result['updated']}.")
