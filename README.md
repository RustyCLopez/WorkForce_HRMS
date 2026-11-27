# WorkForce HRMS

A local Flask application with the approved SmartHR-inspired orange-and-white interface. It uses server-rendered Jinja pages, Flask-WTF forms, SQLAlchemy models, and MySQL for the main application. The application runs locally; no hosting deployment has been created.

## Run WorkForce

Start MySQL in XAMPP, double-click **START_LOCAL.bat** or **START_MYSQL.bat**, keep its terminal open, and visit **http://127.0.0.1:5000**. Both launchers run the same configured MySQL application. The launcher creates a virtual environment and installs requirements if needed. Python 3.11 or newer is required. This development session was tested with Python 3.14.

Sign in using the account provided during setup. Super Admins create HR accounts in Settings and employee portal accounts through the directory. The login screen does not display account credentials. Application records are stored in the MySQL database configured in the private `.env` file. Isolated SQLite fixtures are used only by the automated test suite.

Equivalent PowerShell commands:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

Press **Ctrl+C** in the server window to stop. If port 5000 is already in use, use `run.py --port 5001` and open port 5001 instead. The application binds to this computer only by default.

The launcher checks the configured database before starting the web server. If it reports that the database is unavailable, start MySQL in XAMPP and launch WorkForce again. If MySQL stops while the app is open, WorkForce displays a database connection message with a retry action and returns HTTP 503. Start MySQL, then choose **Try again**. This preserves your session and records. The same check can be run manually with `.\.venv\Scripts\python.exe -m flask --app app check-db`.

## Run with XAMPP MySQL

Setup is already complete on this computer: the private `.env` uses **127.0.0.1:3307**, database **workforce_hrms**. The 13 schema tables, initial Super Admin, and Morning/Afternoon/Night shifts have been created. Start MySQL in XAMPP, then use either launcher. The initial Super Admin is `admin@workforce.com`; use the password provided during setup. Keep this configured `.env`; the steps below are for a fresh setup on another computer.

1. Start MySQL in XAMPP. Apache is needed only if you want to open phpMyAdmin; Flask serves the HRMS.
2. Create an empty `workforce_hrms` database in phpMyAdmin, or import `database/create_database.sql`.
3. Copy `.env.example` to `.env` and configure `DATABASE_URL` for your local MySQL username, password, host, and port. URL-encode special characters in the database password.
4. Generate a random session secret with the command below, then put it in `.env`.
5. Apply the schema migration and create your own Super Admin.
6. Start **START_MYSQL.bat**, **START_LOCAL.bat**, or run `run.py`.

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
# Edit .env before running the next commands.
.\.venv\Scripts\python.exe -m flask --app app db upgrade
.\.venv\Scripts\python.exe -m flask --app app create-admin
.\.venv\Scripts\python.exe run.py
```

Create shifts in Shift Scheduling, add employee records, and supply an initial password to give an employee portal access. Super Admins can add HR administrators in Settings. The initial MySQL migration is included. After future model changes, use `flask --app app db migrate -m "Describe change"` and review the migration before `db upgrade`. Use migrations instead of running `init-db` on an existing database.

An Employee login can be provisioned before the employee's work details are available. To complete its profile, add an employee in the directory using the existing account's email. Leave the initial password blank to preserve that login. Only an active Employee account without a profile can be attached this way; administrator accounts cannot be claimed. Enter the actual employee details before using attendance, leave, or payroll for that person.

The live connection to XAMPP MariaDB 10.4.32 on port 3307 has been verified. Schema migration, Super Admin login, all ten admin screens, both live API views, and a rolled-back insert/read/update check passed against this database. No temporary employee was retained. Concurrent scan transactions and the full device-driven workflows still need team acceptance testing against MySQL.

## Test the workflows

1. Sign in as Super Admin and explore the command center, directory, reports, audit trail, and settings.
2. Add an employee with a shift and initial portal password. Upload a profile photo by clicking the employee avatar. Edit and deactivate records using the row controls.
3. Open Attendance, choose **Phone attendance QR**, select the employee, and generate their QR. Scan it with the phone's normal camera to open the ID and Time In / Time Out controls. Employee directory rows also provide the same QR. The **USB scanner** option remains available for a USB scanner or pasted QR content.
4. A new employee can clock in from two hours before the assigned shift until its end. QR codes expire after five minutes by default. Each QR is valid for one attendance action. Replayed, revoked, expired, and invalid codes are rejected and logged.
5. Generate a fresh QR after at least the default 60-second cooldown to record Time Out. A third scan for a completed shift is rejected. Use a suitable current shift and check existing attendance before recording a scan.
6. Test an overnight shift. Its Time Out belongs to the original shift date. Open shifts older than 24 hours require HR correction.
7. Sign in as Employee, generate your own QR in My Workspace, view your records, request leave, and download your own finalized payslips. A valid signed attendance QR opens the phone card without HR sign-in and permits only that employee's Time In or Time Out. It provides no account access or access to other employees' private records. The general USB scanner API remains HR-only.
8. Sign in as HR Admin and approve/reject leave, assign rotating schedules using non-overlapping date ranges, and enter a justified attendance correction. The original correction values remain in the audit trail, and original scan logs remain intact.
9. Open Payroll Simulator, adjust inputs, and review the server-calculated preview. Save a draft or finalize it. Finalized payroll blocks overlapping payrolls and attendance changes. A Super Admin can reopen it with a written reason, then HR can recalculate and finalize.
10. Export employee, leave, attendance, and payroll reports as CSV or PDF. CSV files can be opened in Excel.

The dashboard metrics, department chart, attendance activity, notifications, and attendance roster poll the server every 5 seconds. This is HTTP polling, not a WebSocket connection. Restoring a background tab immediately refreshes these values.

### Phone testing on your own network

1. Start MySQL in XAMPP. Connect the computer and phone to the same trusted Wi-Fi network.
2. Stop any existing WorkForce terminal with Ctrl+C, then double-click **START_PHONE.bat**. It checks MySQL, detects the computer's LAN IPv4 address, and uses that address for QR links. Keep the terminal open. This does not deploy the application or change `.env` or firewall rules.
3. Open `http://127.0.0.1:5000` on the computer and sign in as HR or Super Admin. Open **Attendance → Phone attendance QR**, select the employee, and choose **Generate phone QR**.
4. Scan the QR with the phone's normal camera and open its link. The phone displays the employee photo/initials, name, employee number, department, position, assigned shift, and recorded Time In / Time Out with their Philippine calendar dates.
5. Choose the available **Time In** or **Time Out** button. Opening the link alone does not record attendance. The server saves its own timestamp to MySQL; phone-submitted dates, employee IDs, and times cannot override it. A success message and the saved time appear on the phone. The system's attendance roster and dashboard update within the next 5-second refresh.
6. Generate and scan a fresh QR for the next action. Each code expires after 5 minutes by default and is consumed only after a successful attendance action. A repeated tap cannot turn Time In into Time Out. The original phone can refresh its saved receipt for up to an hour; the consumed QR cannot record another action. Cooldown, shift hours, approved leave, inactive employees, and finalized payroll restrictions also apply to phone attendance.

If Windows asks for Python network access, allow it on your trusted **Private** network. Guest Wi-Fi or client isolation can prevent the phone from reaching the computer. Check that the phone can open the LAN address printed in the terminal. If the computer has multiple network adapters, run `run.py --lan --lan-ip YOUR-WIFI-IP`; `--port 5001` is also supported. Restart phone mode and generate new QR links after changing networks. The ordinary local launchers retain computer-only defaults and show a phone setup hint if a QR points to loopback.

Equivalent command: `.\.venv\Scripts\python.exe run.py --lan`. For a manually configured LAN run, `QR_BASE_URL` in `.env` and `run.py --host 0.0.0.0` remain supported. An embedded webcam decoder is unnecessary for this flow: the phone camera opens the signed attendance link.

Phone Time In, Time Out, server timestamps, and visibility in the HR roster have been verified against XAMPP MySQL using temporary records in an outer transaction. All test changes were rolled back. A physical phone scan and Wi-Fi/firewall reachability still need confirmation on your devices.

## Payroll rules and limits

- Default schedules: SSS employee share effective January 2025 with PHP 500 salary-credit steps, PhilHealth employee share from the published 2025 schedule, Pag-IBIG Circular 460, and BIR withholding tables effective 2023 onwards. Super Admin can update the active configuration and must record the applicable period and reason. Saved payrolls retain rate version and calculation snapshots.
- Tax uses the **published periodic bracket thresholds**, with decimal half-up rounding to centavos. At PHP 30,000 basic monthly salary and no adjustments, employee SSS is 1,500, PhilHealth 750, Pag-IBIG 200, taxable compensation 27,550, withholding tax **1,007.55**, and net **26,542.45**. This is the rounding alternative explicitly described in the supplied feature reference.
- Semi-monthly contributions are split equally and use the published semi-monthly withholding table. Contribution reconciliation across unequal or irregular cutoffs is not automated.
- Ordinary approved overtime uses monthly salary / 22 working days / 8 hours × 125%. HR chooses approved hours, capped to completed attendance overtime for the period. Potential overtime does not become approved overtime automatically.
- Optional attendance deductions currently apply recorded lateness and undertime from completed shifts. Absence, unpaid leave salary deductions, holidays, rest-day premiums, night differentials, thirteenth-month pay, and annual tax reconciliation require HR-entered adjustments or additional company policy logic. A configurable holiday calendar and leave accrual policy are not included.
- HR must verify that non-taxable earnings qualify. The app tracks a simplified PHP 90,000 annual benefits exemption against finalized payrolls. It does not classify every statutory exemption or de minimis benefit automatically.
- Paid leave uses the employee's stored annual allowance, counting scheduled workdays. Pending requests reserve balance. Configure these starting policies to match the employer's applicable leave rules.
- Employee photos are normalized and stored in the database for this local build. Persistent external object storage and deployment validation remain future work.

Official references:

- [SSS business employer contribution schedule](https://www.sss.gov.ph/wp-content/uploads/2024/12/2025-SSS-Contribution-Table-rev.pdf)
- [PhilHealth premium advisory 2025-0002](https://www.philhealth.gov.ph/advisories/2025/PA2025-0002.pdf)
- [Pag-IBIG member services circulars, including Circular 460](https://www.pagibigfund.gov.ph/about_publication_circulars_memberservices.html)
- [DBM Circular 2024-2 referencing the increased Pag-IBIG maximum fund salary](https://www.dbm.gov.ph/wp-content/uploads/Issuances/2024/Circular-Letter/CIRCULAR-LETTER-NO-2024-2-DATED-FEBRUARY-01-2024.pdf)
- [BIR revised withholding tax table effective 2023 onwards](https://bir-cdn.bir.gov.ph/local/pdf/Annex%20E%20RR%2011-2018.pdf)

## Checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q app api run.py
node --check app/static/app.js
.\.venv\Scripts\python.exe -m pip check
```

The integration tests exercise the real Flask request lifecycle with CSRF protection enabled. Each test uses a separate in-memory database. They cover protected screens, role restrictions, employee validation, QR replay/expiry/cooldown, overnight shifts, leave overlap, decimal payroll computations, finalized payroll locks, payslip downloads, reports, and attendance audit history. Basic live MySQL connection, schema, login, page rendering, and transactional CRUD have also passed. Concurrent MySQL workflows, device-scanner, phone, and team acceptance tests are still needed. Automated browser access was unavailable in this session, and native browser inspection was interrupted by ongoing user input, so visual desktop/mobile verification remains part of your local test run. All page routes were checked through Flask's HTTP test client.

## Project structure

```text
app/
  __init__.py       Application factory, configuration, CSRF, login, errors
  forms.py          Flask-WTF validators
  models.py         SQLAlchemy tables and relationships
  routes.py         Page routes and authorized API operations
  services.py       QR, shift, payroll, audit, and notification rules
  reports.py        PDF payslips and reports
  templates/       Jinja layouts, includes, macros, and module screens
  static/          Local CSS, JavaScript, SVG icons, and logo
migrations/        Alembic / Flask-Migrate initial schema
tests/             Workflow tests and isolated SQLite fixtures
database/          Empty MySQL database setup
START_LOCAL.bat    Configured WorkForce application launcher
START_MYSQL.bat    Configured MySQL launcher
START_PHONE.bat    Same-Wi-Fi phone attendance launcher
run.py             Local development entry point
```

See `docs/LESSON_MAPPING.md` for how the implementation applies Lesson 7 and Lesson 8. The `api/` entry point and `vercel.json` are preparation only. No hosting resource, public URL, deployment, or external database has been created.

To prepare a source-only ZIP for your group, run `.\.venv\Scripts\python.exe scripts/package.py`. The `dist/WorkForce_HRMS.zip` archive includes setup instructions and excludes `.env`, databases, runtime files, and the virtual environment. Each group member can extract it, configure their own MySQL connection, and start the application.
