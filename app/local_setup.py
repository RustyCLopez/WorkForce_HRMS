"""Explicit initial accounts for a fresh local database, never a password reset."""
from datetime import time

import click
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import generate_password_hash

from . import db
from .models import AuditLog, Employee, Setting, Shift, User
from .sample_data import REGISTRY_KEY, SAMPLE_NAMES, seed_employees

INITIAL_ACCOUNTS = (
    ("admin@workforce.com", "WorkForce Admin", "super_admin"),
    ("hr@workforce.com", "HR Administrator", "hr_admin"),
    ("employee@workforce.com", SAMPLE_NAMES[0], "employee"),
)


def setup_needed():
    if db.session.scalar(select(User.id).limit(1)) is not None:
        return False
    if (db.session.scalar(select(Employee.id).limit(1)) is not None or
            db.session.get(Setting, REGISTRY_KEY) is not None):
        raise ValueError("Employee records already exist. Run flask --app app create-admin to create your initial administrator, then manage other accounts through the system. Existing records were preserved.")
    return True


def initialize_local(password):
    if not setup_needed():
        return False
    if not isinstance(password, str) or not 12 <= len(password) <= 200:
        raise ValueError("Use an initial password between 12 and 200 characters.")
    shifts = (("Morning", time(8), time(17)), ("Afternoon", time(13), time(22)), ("Night", time(22), time(7)))
    for name, start, end in shifts:
        if db.session.scalar(select(Shift.id).where(Shift.name == name).limit(1)) is None:
            db.session.add(Shift(name=name, start=start, end=end, break_minutes=60,
                                 grace_minutes=15, weekdays="0,1,2,3,4"))
    db.session.flush()
    # One transaction covers shifts, employees, links and account hashes.
    result = seed_employees(commit=False)
    rusty = db.session.get(Employee, result["ids"][0])
    for email, name, role in INITIAL_ACCOUNTS:
        account = User(email=email, name=name, role=role, active=True,
                       password_hash=generate_password_hash(password))
        db.session.add(account)
        if role == "employee":
            rusty.user = account
            rusty.email = email
    db.session.add(AuditLog(action="Initial accounts created", entity="Local setup",
        after={"accounts": 3, "employees": 5}, reason="Explicit first-run setup for an empty account and employee database."))
    db.session.commit()
    return True


def register_local_setup(app):
    @app.cli.command("setup-local")
    def setup_local():
        """Create initial role accounts, shifts and employees in a fresh database."""
        try:
            if not setup_needed():
                click.echo("Existing accounts found. Login accounts and passwords were kept unchanged.")
                return
            click.echo("First-run setup: this database has no login accounts or employee records.")
            click.echo("Choose an initial password for the three accounts (12 to 200 characters).")
            password = click.prompt("Initial password", hide_input=True, confirmation_prompt=True)
            created = initialize_local(password)
        except (ValueError, SQLAlchemyError) as error:
            db.session.rollback()
            if isinstance(error, ValueError):
                raise click.ClickException(str(error)) from None
            if isinstance(error, IntegrityError):
                raise click.ClickException("Setup records already exist or changed. Run setup-local again; existing accounts were not reset.") from None
            raise click.ClickException("Initial setup could not finish. Start MySQL, configure .env, and run flask --app app db upgrade before trying again.") from None
        if created:
            click.echo("Initial setup complete: 3 login accounts, 5 employees, Morning/Afternoon/Night shifts.")
            for email, _, role in INITIAL_ACCOUNTS:
                label = {"super_admin": "Super Admin", "hr_admin": "HR Admin", "employee": "Employee"}[role]
                click.echo(f"{label}: {email}")
            click.echo("Password for all three accounts: the initial password you just entered.")
            click.echo("You can change each account's password after signing in.")
        else:
            click.echo("Existing accounts found. Login accounts and passwords were kept unchanged.")
