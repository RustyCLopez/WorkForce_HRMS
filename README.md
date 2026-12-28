# WorkForce HRMS

A Flask application with the approved SmartHR-inspired orange-and-white interface. It uses server-rendered Jinja pages, Flask-WTF forms, SQLAlchemy models, and MySQL for the main application. The live installation is [WorkForce HRMS](https://workforce-hrms-etr.vercel.app), hosted on Vercel with TiDB and private Vercel Blob photos. XAMPP remains available for local development. See docs/VERCEL.md.

## Run WorkForce

Start MySQL in XAMPP, double-click **START_LOCAL.bat**, **START_MYSQL.bat**, or **START_PHONE.bat**, and keep its terminal open. All launchers enable phone attendance on the local network and print the computer's Wi-Fi/Ethernet URL. Open that printed address on the computer and phone; **http://127.0.0.1:5000** also works on the computer. The launcher creates a virtual environment and installs requirements if needed. Python 3.11 or newer is required. This development session was tested with Python 3.14.

On a fresh database, the launcher asks you to choose and confirm an initial password (12 to 200 characters). It creates the three role accounts, five official employee records and Morning/Afternoon/Night shifts before opening the server. Existing accounts skip this prompt and keep their passwords and data. Super Admins create additional HR accounts in Settings and employee portal accounts through the directory. The login screen does not display passwords. Application records are stored in the MySQL database configured in the private `.env` file. Isolated SQLite fixtures are used only by the automated test suite.

**A GitHub clone contains source code, not the accounts or database from another laptop.** Creating/importing the schema alone leaves the `user` table empty. Run the initial setup on each new database; credentials from another computer work only if you explicitly choose the same initial password there.

Equivalent PowerShell commands:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app app db upgrade
.\.venv\Scripts\python.exe -m flask --app app setup-local
.\.venv\Scripts\python.exe run.py
```

Press **Ctrl+C** in the server window to stop. If port 5000 is already in use, use `run.py --port 5001` and open port 5001 instead. Startup detects the LAN address and binds to the local network by default. Use `run.py --local-only` for computer-only use without phone QR. If the computer is offline, connect to Wi-Fi or explicitly use that computer-only option.

The launcher checks MySQL connectivity, applies the included Alembic migrations, then checks the application tables before starting the web server. Existing records are preserved; the photo migration adds a nullable account photo and copies any existing linked employee photo. If it reports that the database is unavailable, start MySQL in XAMPP and launch WorkForce again. If MySQL stops while the app is open, WorkForce displays a database connection message with a retry action and returns HTTP 503. Start MySQL, then choose **Try again**. This preserves your session and records. The same check can be run manually with `.\.venv\Scripts\python.exe -m flask --app app check-db`.

## Run with XAMPP MySQL

Setup is already complete on this computer: the private `.env` uses **127.0.0.1:3307**, database **workforce_hrms**. The 17 schema tables (16 application tables plus the migration revision), initial Super Admin, and Morning/Afternoon/Night shifts have been created. Start MySQL in XAMPP, then use either launcher. The initial Super Admin is `admin@workforce.com`; use the password provided during setup. Keep this configured `.env`; the steps below are for a fresh setup on another computer.

1. Start MySQL in XAMPP. Apache is needed only if you want to open phpMyAdmin; Flask serves the HRMS.
2. Create an empty `workforce_hrms` database in phpMyAdmin, or import `database/create_database.sql`.
3. Copy `.env.example` to `.env` and configure `DATABASE_URL` for your local MySQL username, password, host, and port. URL-encode special characters in the database password.
4. Generate a random session secret with the command below, then put it in `.env`.
5. Apply the schema migration and run the initial account setup.
6. Start **START_MYSQL.bat**, **START_LOCAL.bat**, or run `run.py`.

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
# Edit .env before running the next commands.
.\.venv\Scripts\python.exe -m flask --app app db upgrade
.\.venv\Scripts\python.exe -m flask --app app setup-local
.\.venv\Scripts\python.exe run.py
```

The new database has these logins after setup:

| Role | Email |
| --- | --- |
| Super Admin | `admin@workforce.com` |
| HR Admin | `hr@workforce.com` |
| Employee (Rusty) | `employee@workforce.com` |

Use the initial password you entered for all three accounts, then change individual passwords as needed. Passwords are stored as separate salted hashes, never plaintext. Setup never prints or saves the initial password to source files. Only Rusty's initial employee profile receives a login; add portal passwords through Employee Management for the other four profiles when needed. Historical attendance, photos and payroll from another laptop are not copied by cloning.

If the app opens but none of the shared credentials work and the `user` table is empty, run `git pull`, then **START_PHONE.bat** again. Alternatively, run `db upgrade` and `setup-local` from the command block above. Choose the initial password when prompted. `check-db --require-account` reports a clear setup instruction if no account exists.

`setup-local` is repeatable: when any account exists it does nothing and never resets a password or changes roles. If employee records already exist without any accounts, it stops and tells you to run `flask --app app create-admin`; this preserves those employee records. You can also use `create-admin` instead of the full setup when you want only an initial administrator. All initial shifts, employee links and accounts are committed together; a failed setup rolls back its changes. Existing shift definitions are kept unchanged.

Edit the initial employee details and shifts to match your team. Add employee records and supply an initial password to give them portal access. Super Admins can add HR administrators in Settings. The initial MySQL migration is included. After future model changes, use `flask --app app db migrate -m "Describe change"` and review the migration before `db upgrade`. Use migrations instead of running `init-db` on an existing database.

An Employee login can be provisioned before the employee's work details are available. To complete its profile, add an employee in the directory using the existing account's email. Leave the initial password blank to preserve that login. Only an active Employee account without a profile can be attached this way; administrator accounts cannot be claimed. Enter the actual employee details before using attendance, leave, or payroll for that person.

The live connection to XAMPP MariaDB 10.4.32 on port 3307 has been verified. Schema migration, Super Admin login, all ten admin screens, both live API views, and a rolled-back insert/read/update check passed against this database. No temporary employee was retained. Concurrent scan transactions and the full device-driven workflows still need team acceptance testing against MySQL.

## Test the workflows

1. Sign in as Super Admin and explore the command center, directory, reports, audit trail, and settings.
2. Add an employee with a shift and initial portal password. Upload a profile photo by clicking the employee avatar. Edit and deactivate records using the row controls.
3. Open Attendance, choose **Phone attendance QR**, select the employee, and generate their QR. Scan it with the phone's normal camera to open the ID and Time In / Time Out controls. Employee directory rows also provide the same QR. The **Camera / USB scanner** option supports a built-in camera, external webcam, USB QR scanner or pasted QR content.
4. An employee can clock in from two hours before the assigned shift. Late arrivals remain allowed, including after the nominal shift end for the resolved shift. The server records the arrival as Present and independently checks punctuality against the shift's configurable grace period. Too-early arrivals, non-working days, approved leave, and finalized payroll remain protected. HR can use **Shift Scheduling > Assign shift** for the actual work date and hours; a dated assignment preserves the default shift for other days. Time Out requires an existing Time In, the cooldown, and a fresh QR. QR codes expire after five minutes by default. Each QR is valid for one attendance action. Replayed, revoked, expired, and invalid codes are rejected and logged.
5. Generate a fresh QR after at least the default 60-second cooldown to record Time Out. A third scan for a completed shift is rejected. Use a suitable current shift and check existing attendance before recording a scan.
6. Test an overnight shift. Its Time Out belongs to the original shift date, even after a rotation or weekday edit. A 01:00 shift can receive its early Time In from 23:00 on the previous calendar date. Open shifts older than 24 hours, multiple open shifts and invalid saved timestamps require HR correction.
7. Sign in as Employee, generate your own QR in My Workspace, view your records, request leave, and download your own finalized payslips. A valid signed attendance QR opens the phone card without HR sign-in and permits only that employee's Time In or Time Out. It provides no account access or access to other employees' private records. The general USB scanner API remains HR-only.
8. Sign in as HR Admin and approve/reject leave, assign rotating schedules using non-overlapping date ranges, and enter a justified attendance correction. The original correction values remain in the audit trail, and original scan logs remain intact.
9. Open Payroll Simulator, adjust inputs, and review the server-calculated preview. Save a draft or finalize it. Finalized payroll blocks overlapping payrolls and attendance changes. A Super Admin can reopen it with a written reason, then HR can recalculate and finalize.
10. Export employee, leave, attendance, and payroll reports as CSV or PDF. CSV files can be opened in Excel.

The scanner chooses Time In or Time Out from the saved attendance session and
assigned shift. An open session takes priority over the current calendar date.
After completion, scans remain blocked until the next eligible shift window.
Dashboard and attendance history include actual scans around midnight and show
the assigned shift date beside the actual Time In / Time Out dates. DTR and
payroll continue using the originating shift date and saved late seconds.

Signed-in employees can use **Refresh attendance QR** on their phone card or
expired-code page; HR can refresh employee codes within existing permissions.
Renewal creates an expiring, single-use token and revokes the older code. Public
expired links cannot renew themselves. Verification and renewal do not record
attendance until a valid attendance POST is confirmed. HR overrides and
correction requests remain alternatives for missed scans.

`SCAN_COOLDOWN_SECONDS` (default `60`) and `QR_EXPIRY_SECONDS` (default `300`)
must be positive whole seconds. Set them in local `.env` or the Vercel project's
Production environment settings, then restart or redeploy. Server timestamps
are captured once after scan locks, stored as UTC, and displayed through the
`Asia/Manila` IANA timezone; `tzdata` supports Windows installations.

All authenticated modules use Server-Sent Events (SSE): dashboard, employees, attendance, schedules, leave, payroll, reports, scan history, employee workspace, audit trail, settings, profile, and notifications. A successful SQLAlchemy commit wakes connected browsers immediately. Read-only requests and rolled-back changes do not broadcast. Each browser fetches its current authorized view, preserving URL filters, text/caret position, report dates, open dialogs, unsaved forms, and generated QR codes. New rows retain their edit/approve/upload controls without reloading the page.

Phone attendance and public digital IDs also subscribe to scoped live signals, including photo changes. SSE messages contain opaque revisions, not employee/payroll data; normal authenticated or signed-QR routes enforce visibility. Connections release SQL connections while waiting, revalidate access, and reconnect automatically. Inactive accounts and employee IDs lose access. A 3-second heartbeat refreshes time-dependent displays and detects visible changes made directly in the database or another server process. A 2-second recovery check resumes updates while streaming is unavailable; a stalled open stream is replaced after 10 seconds. Returning to a background tab reconnects and refreshes the view.

Live updates also synchronize the header date, profile identity, notification state, pending leave/work-request badges, and employee/shift/department choices. Open forms retain their selected record and unsaved inputs while receiving new choices. Generated QR codes are watched until they are consumed, revoked, replaced, or expired; their computer display then requests a fresh QR. Table scroll and expanded payroll details remain on the same record. Going offline pauses requests; returning online or reopening a tab immediately refreshes its authorized view.

Unchanged authorized views return HTTP 304 with a renewed CSRF token instead of retransmitting their HTML and photos. Roster shift/default-history lookups and annual leave ledgers are batched, and non-dashboard live views no longer rebuild the entire dashboard. Isolated checks with both 125 and 525 employees used the same SELECT counts: profile 7, dashboard 15, attendance 12, schedules 12, and leave 9. A full year of shift resolution uses two batch queries after loading the employee's baseline shift. Leave submission also resolves its date range in batches. These are query-count checks, not a concurrent-user capacity guarantee.

The local launcher runs one threaded Flask process. The local commit broker is process-local. Vercel uses short authorized live-view requests every two seconds so instances read the same committed database records.

### Automatic late detection

Attendance stores **presence** and **punctuality** separately, so a late employee is both **Present** and **Late**. Time In uses the server timestamp. Arrival at exactly the scheduled start plus the grace period is On time. Once that allowance is exceeded, late duration is measured from the scheduled start, to the second. For an 08:00 shift with 15 minutes of grace, 08:15:00 is On time with zero late minutes; 08:20:30 is Present and Late by 20 minutes 30 seconds. MySQL saves exact seconds and decimal minutes to four decimal places.

The HR dashboard's **Late Employees** card shows name, employee ID, department, scheduled date/hours, grace period, actual Time In, late duration, and both statuses. It updates after the attendance commit through the existing live connection. The Employee workspace, phone receipt, attendance history, DTR/exports, and payroll preview use the same saved delay. Morning, afternoon, night, and dated rotating assignments share these rules. Overnight arrivals and checkouts retain the originating shift date; the dashboard also includes arrivals after midnight. Stale open shifts still require HR correction after 24 hours.

Authorized attendance overrides recalculate punctuality, late duration, worked time, undertime, and potential overtime against the attendance record's assigned shift. Clearing Time Out clears the associated duration totals. Audit history retains the before/after values, and approved overtime returns for review when attendance changes. Finalized payroll locks remain in force.

Recording lateness does **not** authorize a salary deduction. In **Settings > Payroll configuration**, effective policies for lateness and undertime deductions default to off, including for older configurations. Each deduction requires its policy to be enabled and HR to explicitly select **Apply policy-authorized lateness and undertime deductions** in the simulator. The preview shows recorded delay and each authorized deduction separately. Previously saved payroll calculations remain unchanged. Startup applies the included punctuality migration and backfills derived fields while retaining employee/account relationships and saved payroll snapshots; back up the database before upgrading another installation.

**Deductible lateness** is a separate effective policy choice: use the delay from scheduled start once grace is exceeded, or exclude the grace period from deductible time. Neither choice changes the recorded arrival delay or Present/Late status. Before authorizing lateness/undertime deductions, Super Admin must record the applicable company policy, agreement, or legal basis reviewed by HR. Legacy enabled configurations without that basis produce zero lateness/undertime deduction and a finalization review item when attendance deductions are selected. The preview, saved calculation and payslip distinguish recorded delay, deductible seconds and monetary amounts. Per-attendance deductible late/undertime seconds and the policy basis are retained in the payroll snapshot.

There is no fixed lateness fine or rounding of time up to penalty blocks. Proposed lateness plus undertime exceeding the shift's scheduled paid duration is held at zero for that entry and blocks finalization for HR review. This is an arithmetic safeguard, not a determination of legal entitlement. HR must verify the divisor, covered time, applicable agreement and labor rules; saving a policy does not confer legal authority. The [Supreme Court's discussion of wage-deduction limits in Marby Food Ventures v. Dela Cruz](https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/21/66437) explains why policy settings cannot replace an applicable legal basis.

### Phone testing on your own network

1. Start MySQL in XAMPP. Connect the computer and phone to the same trusted Wi-Fi network.
2. Stop any existing WorkForce terminal with Ctrl+C, then double-click **START_PHONE.bat** (the other launchers also support phones by default). It checks MySQL, detects the computer's LAN IPv4 address, and uses that address for QR links. Keep the terminal open. This does not deploy the application or change `.env` or firewall rules.
3. Open `http://127.0.0.1:5000` on the computer and sign in as HR or Super Admin. Open **Attendance → Phone attendance QR**, select the employee, and choose **Generate phone QR**.
4. Scan the QR with the phone's normal camera and open its link. The phone displays the employee photo or default avatar, name, employee number, department, position, assigned shift, and recorded Time In / Time Out with their Philippine calendar dates.
5. Choose the available **Time In** or **Time Out** button. Opening the link alone does not record attendance. The server saves its own timestamp to MySQL; phone-submitted dates, employee IDs, and times cannot override it. A success message and the saved time appear on the phone. Connected system screens receive the update through the live connection as soon as the transaction commits.
6. Generate and scan a fresh QR for the next action. Each code expires after 5 minutes by default and is consumed only after a successful attendance action. A repeated tap cannot turn Time In into Time Out. The original phone can refresh its saved receipt for up to an hour; the consumed QR cannot record another action. Cooldown, shift hours, approved leave, inactive employees, and finalized payroll restrictions also apply to phone attendance.

If Windows asks for Python network access, allow it on your trusted **Private** network. Guest Wi-Fi or client isolation can prevent the phone from reaching the computer. Check that the phone can open the LAN address printed in the terminal. If the computer has multiple network adapters, run `run.py --lan-ip YOUR-WIFI-IP`; `--port 5001` is also supported. Restart and generate new QR links after changing networks. The QR panel shows its phone address. An old QR containing `127.0.0.1` cannot work on a phone: refresh the computer's page and generate a fresh QR. The API now rejects loopback, unspecified, and link-local QR addresses before creating a code or revoking an existing one.

Equivalent command: `.\.venv\Scripts\python.exe run.py` (`--lan` remains supported). For a manually managed Flask server, configure `QR_BASE_URL` to the computer's reachable LAN URL and bind Flask to `0.0.0.0`. When `QR_BASE_URL` is blank, a request through the LAN URL can use that request address; a request through localhost is rejected. In this phone workflow, the phone camera opens the signed attendance link.

Phone Time In, Time Out, server timestamps, and visibility in the HR roster have been verified against XAMPP MySQL using temporary records in an outer transaction. All test changes were rolled back. A physical phone scan and Wi-Fi/firewall reachability still need confirmation on your devices.

### Laptop camera and external webcam attendance

1. Connect the USB webcam before the presentation, or use the laptop's built-in camera. Start WorkForce and open `http://localhost:5000` or `http://127.0.0.1:5000` on the scanning computer.
2. Sign in as HR Admin or Super Admin. Open **Attendance > Camera / USB scanner**, click **Start camera**, and allow camera access. Choose the external webcam from **Camera** if the browser starts with the built-in camera.
3. Generate a fresh employee attendance QR and choose **Enlarge QR** before showing it to the webcam, for example on the employee's phone. Enlarging keeps the same QR and expiration. Laptop/front-camera previews are mirrored to follow your movement; use **Mirror preview** if your webcam needs the other orientation. Rear phone cameras start without mirroring. The scanner requests HD video where supported and uses native detail in the central target when needed. A recognized valid QR records attendance automatically and displays the employee receipt. The first valid scan records Time In; a fresh QR records Time Out after the existing cooldown. Remove each QR from view before presenting the next one.
4. **Stop camera** or close the scanner when finished. A USB QR scanner or pasted QR link can still use the text field and **Record attendance** button.

Camera access needs localhost or HTTPS and browser/Windows camera permission. A plain HTTP Wi-Fi IP address can still serve the phone attendance workflow but generally cannot open a browser webcam. If a camera is unavailable, check Windows camera privacy permissions, close other apps using it, reconnect the webcam, and choose it again. Frames are decoded on this computer; WorkForce does not record or upload camera video. Existing signed-token expiry, single-use protection, server timestamps, role restrictions, shift/late rules and payroll locks apply to every scanner method. Ordinary employee-number barcodes are not attendance credentials. Confirm the physical webcam, lighting and QR readability on the presentation laptop before presenting.

## Workspace interface

Super Admin and HR Admin have role-specific dashboard shortcuts. The Employee workspace includes its own attendance summary, assigned shift hours, leave balance, QR controls, and recent payslips. Page titles and navigation match the signed-in role.

Use **Find a page** or **Ctrl+K** to search the pages available to your account. Arrow keys move through the results and Escape closes the dialog. On phones and tablets, the menu opens a drawer with a backdrop, keyboard focus containment, and a close control. Wide record tables scroll inside their cards and can be reached with the keyboard. Filters have a reset action when a query is active.

Forms show errors inside the form and preserve unsaved values. Saving shows a busy indicator and prevents duplicate submissions. Password fields have an explicit Show/Hide control. Payroll reopening uses an application dialog with a required reason. Live updates preserve busy forms, drafts, and generated QR codes.

After updating this checkout, restart the server and use **Ctrl+F5** on the computer to load the current interface assets. The interface uses local assets and does not require an external font or UI service.

Audit Trail details use readable field labels, formatted dates, Philippine timestamps and amounts. Updates show only changed fields with Before/After values; export events show their date range and file format. Original audit snapshots remain unchanged. Photo payloads and security values are hidden in the view, and long snapshots show up to 100 field changes. The audit display update passed 15 focused Python checks, 29 Node UI checks and a read-only MySQL page/live-view check.

## QA report updates (27 December 2026)

The four QA enhancements are implemented within the existing modules:

- **Employee names:** onboarding and editing use first name, optional middle initial, last name and optional extension. Verified parts compose the shared display name. Blank or whitespace-only required names show linked inline errors; correcting the input or keeping a legacy name clears them. Existing full names stay intact until HR verifies their components; keep **Keep the existing name while editing other details** selected for other edits. Names are never split by guessing. Repeated sample seeding preserves verified names and linked accounts.
- **Kiosk sounds:** one short beep confirms a server-accepted attendance scan; two low pulses indicate a rejected or unconfirmed scan. **Sound on/off** remembers the browser preference. Start the kiosk or use the sound control to satisfy browser audio permissions. A blocked/muted speaker does not block attendance; the visual receipt remains available.
- **Payroll employee search:** search by partial name, employee number or department, then choose a result. Arrow keys, Enter, Escape and the clear button are supported. Unmatched text cannot submit a previous employee, and a pending previous preview cannot replace the selected employee's result.
- **Sign-out confirmation:** every authenticated role uses the same confirmation dialog. Cancel receives initial focus; Escape, close and backdrop return to the current page with drafts preserved. Confirm uses the existing CSRF-protected logout endpoint and audit event.

Before running an updated existing installation, update dependencies, start MySQL and apply the additive name migration:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app app backup-db
.\.venv\Scripts\python.exe -m flask --app app db upgrade
```

Revision `b38dc7ae0622` adds four nullable columns without renaming existing records or changing employee/account/attendance/payroll IDs. The normal launchers also run migrations. Hosted installations must apply the migration with their migration account before deploying the updated runtime. Do not reset an existing database or rerun initial setup to add these columns.

## Your profile photo

Super Admin, HR Admin, and Employee can open **My Profile** from the sidebar or click their account avatar/name at the top. Choose **Update photo**, select a JPG, PNG, or WebP up to 4 MB, review its preview, and save. The server validates the actual image, applies its EXIF orientation, crops it to 240 x 240, and stores a normalized JPEG rather than the original file or metadata.

The photo appears in the account header and profile. If the account has a linked employee, the same photo appears in the employee directory, attendance/leave/payroll displays, employee workspace, and Digital ID. Existing open screens update through the live connection. Removing an employee photo restores a neutral avatar. The self-service endpoint always changes the signed-in account, regardless of any submitted user ID. HR cannot modify an administrator-linked profile; a Super Admin can.

HR and Super Admin can upload a photo while adding or editing an employee, click a directory avatar, or use **Update employee photo** on the Digital ID. Each editor previews the selected photo and can remove the current picture. The employee form includes contact number, verified name parts, number, email, department, position, status, and hire date alongside existing salary/shift/account fields. Contact numbers are optional; existing clients that omit the field preserve its value. Public ID and phone QR views contain only work identity and attendance, excluding contact number, email and salary. Changing a photo or name preserves the employee's primary key, attendance/payroll links, public ID and existing QR tokens. Financial payroll snapshots and original audit text remain preserved; payslip name headings and scan display names use the current employee record.

MySQL stores an opaque `media:<generated-id>.jpg` reference in the existing photo columns. Images are private normalized JPEG files under `instance/media`, configurable through `MEDIA_ROOT`. Only the current image reference can be served; old image URLs stop working after replacement or removal. Inactive employee images are unavailable anonymously. Retained private image objects allow historical backups to remain consistent. Upload failures roll back employee edits, and uncommitted new files are cleaned up. Local backup files now include all referenced images, with validation on restore.

Before upgrading an existing installation, create a backup, then run:

```powershell
.\.venv\Scripts\python.exe -m flask --app app db upgrade
.\.venv\Scripts\python.exe -m flask --app app migrate-photos
```

`migrate-photos` moves older inline photos to configured storage, synchronizes linked accounts, and is safe to run again. Existing inline photos remain readable during the transition. For future hosting without persistent disks, install `requirements-media.txt`, set `MEDIA_STORAGE_BACKEND=s3`, and configure a private S3-compatible bucket using the options in `.env.example` and provider credentials in private environment variables. Flask serves the images; the bucket does not need public access. Do not use an ephemeral Vercel filesystem for permanent uploads. No deployment is performed by this setup.

## Official sample employees

The seed command creates Rusty Cortez Lopez, Ervin Hienz Peralta Cangco, John Robert Dacapias Maravilla, Cedric Johanns Carreon Sorrera, and Katerina Dawn Palisoc Loresco. Names live in employee records; screens and reports retrieve them through employee relationships.

```powershell
.\.venv\Scripts\python.exe -m flask --app app seed-employees
```

The first run records the five employee IDs in a seed registry. Later runs reuse those IDs, preserve edited profile details, and never reset passwords or financial records. New rows use reserved sample numbers and `example.com` placeholder email addresses, Operations / Staff, PHP 30,000 monthly salary, the current hire date, and Morning shift. Use `--hired-on YYYY-MM-DD` and `--salary AMOUNT` to choose initial values. No fabricated photos, contact numbers or new login accounts are created. HR can replace the initial details in Employee Management.

To reuse Rusty's existing record, explicitly pass `--existing-rusty EMPLOYEE_NUMBER` on the first run. It accepts only an existing Rusty Lopez / Rusty Cortez Lopez employee record and preserves its ID/account. `--adopt-legacy` optionally adopts only exact matches for the old five sample number/name/email signatures. Unrelated records are never renamed, and number/email collisions stop the operation. The local database uses the existing Rusty account and retains Noel separately.

## Payroll rules and limits

- Default schedules: SSS employee share effective January 2025 with PHP 500 salary-credit steps, PhilHealth employee share from the published 2025 schedule, Pag-IBIG Circular 460, and BIR withholding tables effective 2023 onwards. Super Admin saves immutable configurations with an effective date, official basis, and company policy. A cutoff crossing a configuration change must be split. Existing figures are retained; this change does not update the statutory schedules. Saved payrolls retain the full rates, policy, employee identity, and DTR used for their calculations.
- Tax uses the **published periodic bracket thresholds**, with decimal half-up rounding to centavos. At PHP 30,000 basic monthly salary and no adjustments, employee SSS is 1,500, PhilHealth 750, Pag-IBIG 200, taxable compensation 27,550, withholding tax **1,007.55**, and net **26,542.45**. This is the rounding alternative explicitly described in the supplied feature reference.
- Full semi-monthly cutoffs receive half the monthly salary and contribution allocation and use the published semi-monthly withholding table. The calendar allocation below applies to partial periods and mid-cutoff hires. Contribution reconciliation across variable earnings or rate changes, and annual tax reconciliation, are not automated.
- Ordinary overtime defaults to monthly salary / 22 working days / 8 hours x 125%; those policy inputs are configurable by effective date. An approved overtime request supplies the payroll limit. The simulator can include every approved minute automatically, or HR can select fewer hours. Potential overtime does not become approved overtime automatically.
- Lateness and undertime deductions each require an enabled effective company policy, a recorded HR-reviewed policy basis and HR's explicit attendance-deduction selection; both policies default to off. Recorded seconds remain visible even when no deduction is authorized. Scheduled absences and approved unpaid leave deductions also follow the effective policy and default to off. HR reviews these counts and explicitly confirms the DTR before finalizing. Holidays, rest-day premiums, night differentials, thirteenth-month pay, and annual tax reconciliation still require HR-entered adjustments or additional company policy logic. A configurable holiday calendar and leave accrual policy are not included.
- HR must verify that non-taxable earnings qualify. The app tracks a simplified PHP 90,000 annual benefits exemption against finalized payrolls. It does not classify every statutory exemption or de minimis benefit automatically.
- Paid leave uses the employee's stored annual allowance, counting scheduled workdays. Pending requests reserve balance. Configure these starting policies to match the employer's applicable leave rules.
- Account and employee photo references stay in MySQL; normalized image files use configurable private filesystem, S3-compatible storage or private Vercel Blob. The live installation uses verified TLS, a database account restricted to application records, and persistent private Blob storage.

Official references:

- [SSS business employer contribution schedule](https://www.sss.gov.ph/wp-content/uploads/2024/12/2025-SSS-Contribution-Table-rev.pdf)
- [PhilHealth premium advisory 2025-0002](https://www.philhealth.gov.ph/advisories/2025/PA2025-0002.pdf)
- [Pag-IBIG member services circulars, including Circular 460](https://www.pagibigfund.gov.ph/about_publication_circulars_memberservices.html)
- [DBM Circular 2024-2 referencing the increased Pag-IBIG maximum fund salary](https://www.dbm.gov.ph/wp-content/uploads/Issuances/2024/Circular-Letter/CIRCULAR-LETTER-NO-2024-2-DATED-FEBRUARY-01-2024.pdf)
- [BIR revised withholding tax table effective 2023 onwards](https://bir-cdn.bir.gov.ph/local/pdf/Annex%20E%20RR%2011-2018.pdf)

### Cutoffs and prorated basic pay

Monthly payroll uses the whole calendar month. Semi-monthly payroll uses **1–15** or **16–month end**; a cutoff cannot cross months or semi-monthly halves. **Use standard cutoff** fills these dates in the simulator. A shorter draft or preview is allowed with prorated salary, while finalization requires the full applicable cutoff. Mid-cutoff hires may start on their hire date or include unpaid pre-hire days in the full cutoff. An effective payroll-configuration change permits only the corresponding complete segments. Future cutoffs and arbitrary one-day cutoffs cannot be finalized. All overlapping saved payrolls are checked, including legacy partial payrolls that coexist with a draft.

The application's salary allocation reserves half the monthly amount for each semi-monthly half, then allocates that half by its calendar days. Cumulative cent rounding ensures disjoint segments add back to the monthly salary without duplicating a rounding cent, even when monthly and semi-monthly previews are compared. Days before hire receive zero basic pay. This is the implemented company calculation basis; the statutory tax tables are unchanged. With a PHP 30,000 salary in November, a one-day preview has PHP 1,000 basic pay, a full half has PHP 15,000, and a November 20 hire receives PHP 11,000 through November 30. In a 31-day month, the second half divides its PHP 15,000 across 16 days.

Contribution amounts are calculated on the normalized monthly earnings basis and allocated to the same paid calendar days, rather than repeating full-period deductions in every short preview. The preview, saved payroll calculation basis, and PDF payslip show the paid dates, day count, and allocation method. Recorded absence/leave/late/undertime deductions still follow their separate effective policies. Already saved payroll snapshots remain unchanged; a Super Admin must reopen a finalized payroll with a reason before controlled recalculation.

## DTR and approval workflows

**Daily Time Records / My DTR** shows every day in the selected range for an accessible employee, including rest days, days before hire, approved leave, absences, missing Time Out, and recorded minutes. Choose an employee and cutoff, then download PDF or CSV. Overnight work stays on its original shift date. All times are Philippine local time.

**Work Requests / My Work Requests** supports overtime and attendance corrections. Employees can submit only for their own profile; HR can assist any accessible employee. Overtime requests specify a completed shift date, minutes, and reason. Another HR administrator approves or rejects with a written reason, and approved minutes cannot exceed the request or recorded overtime. A correction includes proposed times and a reason category. HR approval uses the same audited attendance override and detects intervening attendance changes. Attendance edits return previously approved overtime to Pending for a fresh review. Pending requests can be cancelled with a reason. Each shift has one overtime request and its retained decision history.

The payroll simulator displays absence/unpaid-leave counts, applicable deduction policy, and approved OT. Missing Time Out, missing schedules, unfinished shifts, pending leave/corrections/OT, and unreviewed potential OT block finalization. Drafts can still be saved for review. Finalization also requires the review checkbox; the server rechecks all records inside the employee transaction lock. Use all approved OT to calculate from exact approved minutes without losing fractional-hour precision. Saved payrolls retain a complete configuration and DTR snapshot, and existing finalized payroll locks remain in force.

**Shift Scheduling** includes paginated assignment history. HR can edit or cancel future dated assignments with a mandatory reason. Started schedules, recorded attendance, finalized payroll, overlapping active assignments, and leave working-day counts are protected. Cancellation retains the assignment and audit history; the employee's default schedule applies again.

Changing an existing employee's **Default shift** requires a **future effective date** and a written reason. Changes are appended after the latest scheduled default change. The previous default remains in effect for earlier dates, preserving historical absences and leave counts. Resolve overlapping future pending/approved leave before changing its default working days; recorded attendance and finalized payroll are also protected. Dated assignments take priority over the effective default. The employee editor shows its latest ten default entries, and Shift Scheduling shows the latest 50 entries within the user's permissions. DTR, leave day counts, phone attendance, and weekly schedules use the same dated resolver. The migration preserves every existing default as an original baseline.

**Leave Management / My Leave** includes a yearly ledger: allowance, approved days, reserved pending days, available days, and approved unpaid days. Paid leave types continue to share one annual allowance. Rejection requires a written reason. Pending or approved future leave can be cancelled with a reason, releasing its days. The employee overview uses the same available balance. Annual accrual, separate type-specific entitlements, half-day leave, and holiday exclusion are not automated.

**QR Scan History** and **Audit Trail** search the full history on the server, support Philippine-date ranges, and paginate 25 rows at a time. Scan history also supports an exact outcome filter. Search is applied before pagination. Work requests and schedule assignments also have pagination.

## Reports, payroll settings and workflow improvements

**Reports & Analytics** shares date, department and employee search filters between its paginated preview and CSV/PDF exports. Search supports employee name, ID, email and position; `%` and `_` are treated literally. The attendance trend shows Present and its Late subset without adding Late twice. Exact counts are available below the chart, and recorded lateness is separate from deductions. The selected period is limited to 366 days. Leave and payroll include full saved records overlapping the range; finalized net payroll is separate from drafts. Employee Directory reflects current profiles. Reports remain restricted to HR and Super Admin, and use the existing live updates.

**Super Admin Settings** now uses labeled peso and percentage fields for contributions and both withholding tables. Saved configurations display readable rates and company rules. Existing formulas, rates, effective dates, HR policy authorization and finalized snapshots remain unchanged. Validation rejects empty fields, invalid brackets and percentages over 100%, including direct API requests.

**Work requests and record validation:** a cancelled overtime request can be submitted again for the same completed shift. Its previous details remain in audit, while approval, recorded-OT limits and finalized-payroll locks still apply. New dated shifts start today or later and cannot precede the hire date. Inactive employees cannot receive new assignments or submit leave; leave approval rechecks employment status and hire date. Integer inputs reject fractional values rather than silently truncating them. Notifications fetch only their active recipients.

**Shared UI** includes clearer wide-table scroll guidance, improved narrow-screen forms/dialogs, keyboard page search, independent password visibility controls and notification focus handling. These enhancements apply across the role workspaces and retain the orange-and-white theme.

For an existing installation, back up before upgrading:

```powershell
.\.venv\Scripts\python.exe -m flask --app app backup-db
.\.venv\Scripts\python.exe -m flask --app app db upgrade
```

Migration `a27cb69da561` widens audit identities to preserve valid long email addresses during sign-in and account administration. It retains existing rows and refuses a downgrade that would truncate audit history. Restart the running Flask server after updating source files.

## Local backup and recovery

Run this in the project terminal while MySQL is available:

```powershell
.\.venv\Scripts\python.exe -m flask --app app backup-db
```

The compressed logical backup is stored in ignored `instance/backups/`. It includes employee information, referenced profile images and account password hashes; keep the file private. It excludes `.env` and connection secrets. Existing destinations are never overwritten. The backup records its schema, migration revision, record counts, and SHA256 checksum.

To recover, create a separate empty MySQL database, configure that target in `.env`, and migrate it to the backup's schema revision. Stop any running WorkForce server before switching databases. Then run:

```powershell
.\.venv\Scripts\python.exe -m flask --app app db upgrade
.\.venv\Scripts\python.exe -m flask --app app restore-db "C:\path\to\WorkForce-backup.json.gz" --confirm-database YOUR_EMPTY_DATABASE_NAME
```

For an older backup, use `db upgrade BACKUP_REVISION` to create its matching schema, restore, then run `db upgrade` to reach the latest version. Restore checks the exact configured target name, checksum, complete table schema, and migration revision before inserting. It refuses nonempty databases and rolls back failed inserts. This is an empty-database recovery workflow; it does not merge backups into existing records. The expanded restore limit is 256 MB. SQLite round-trip tests and a restore of this computer's backup into a disposable XAMPP MySQL database passed; the original database was preserved and the disposable target was removed.

## Checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q app api run.py
node --check app/static/app.js
node --check app/static/phone.js
node --check app/static/live.js
node --check app/static/camera-scanner.js
.\.venv\Scripts\python.exe -m pip check
```

The integration tests exercise the real Flask request lifecycle with CSRF protection enabled, using isolated SQLite databases. Shared fixtures use a fixed clock, with separate checks for month ends, leap years, shift boundaries, and year rollover. They cover protected screens, ownership, QR safeguards, leave, exact lateness, HR corrections (including clearing old checkout totals), cutoff validation/proration, default-shift history, reviewed deduction basis, grace treatment, excessive-delay safeguards, payroll snapshots/locks, reports, and commit-driven live updates. The latest full backend run passed 222 tests (including the optional two-session HTTP transport check). All 119 Node UI tests passed, including native required-name validation, legacy name error cleanup, audio, payroll-search race and sign-out cases. The latest inline validation change also passed nine focused Python checks and real Flask/browser creation, payroll and logout checks across all three roles. The local MySQL name migration preserved all 238 existing records exactly, and 16 protected-page checks passed across all three roles. Isolated headless Edge checks verified the new name forms, draft-preserving logout, kiosk sound control and payroll keyboard/search behavior at desktop, phone and landscape sizes; wide dialogs remain within the viewport. Camera coverage includes actual upright/sideways QR decoding, explicit permission, device selection/hotplug, track cleanup, single-flight scans, safe receipts, HR-only assets and unchanged phone privacy; physical webcam acceptance remains for the team. UI checks include effective-date fields, cutoff date selection, draft/QR preservation, employee multipart uploads, photo previews/removal, reconnects, late receipts, and visible zero counts. Employee media checks cover supported formats, invalid files/size, ownership, storage failure rollback, legacy conversion, private ID fields, idempotent seed adoption, preserved financial snapshots and media backup recovery. A disposable MySQL database also verified migration, backup/restore with actual media, unchanged QR validity after photo changes, late Time In/Time Out, duplicate rejection, payroll policy defaults and protected pages. The S3 adapter is checked with a mocked client. Private Vercel Blob round trips, transfer of 238 records and two photos into TiDB, all three production role logins, phone QR views, and cross-session live refresh passed. Physical camera/speaker and team acceptance testing remain for your devices. Earlier desktop and 400-pixel checks covered Late Employees, Employee workspace, DTR and request layouts. Disposable XAMPP databases verified nonempty-schema migration/downgrade/upgrade, preserved identities/payroll snapshots, late/duplicate scans, HR recalculation, one-day preview proration/finalization rejection, dated default-shift resolution, and recorded-versus-deductible seconds saved with their monetary amount and PDF payslip. Larger concurrent MySQL load, physical scanner/phone, and team acceptance checks remain for your devices. Fresh-clone setup checks also verified all three real role logins, initial shifts and employee links, cancelled/invalid password handling, transactional rollback and repeated setup without account resets. The same initial setup and login workflow passed against a disposable empty XAMPP MySQL database. All page routes were checked through Flask's HTTP test client.

Optional UI tests (Node 26 on this development computer; Node is unnecessary to run the HRMS):

```powershell
npm.cmd ci --ignore-scripts
npm.cmd run test:ui
# Optional loopback HTTP transport check; uses a disposable SQLite database.
$env:WORKFORCE_HTTP_TESTS = '1'
.\.venv\Scripts\python.exe -m unittest tests.test_realtime_http -v
Remove-Item Env:WORKFORCE_HTTP_TESTS
```

## Project structure

```text
app/
  __init__.py       Application factory, configuration, CSRF, login, errors
  forms.py          Flask-WTF validators
  models.py         SQLAlchemy tables and relationships
  routes.py         Page routes and authorized API operations
  services.py       QR, shift, payroll, audit, and notification rules
  reports.py        PDF payslips and reports
  realtime.py       Commit-driven SSE signals and bounded stream connections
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

See `docs/LESSON_MAPPING.md` for how the implementation applies Lesson 7 and Lesson 8. The `api/` entry point, Python runtime, persistent private photo adapter and `vercel.json` are configured for Vercel. The published WorkForce project uses an online TiDB database and private Blob photos in Singapore. Local and online databases are separate installations; new local changes do not synchronize automatically. Deployment configuration and checks are in [docs/VERCEL.md](docs/VERCEL.md).

To prepare a source-only ZIP for your group, run `.\.venv\Scripts\python.exe scripts/package.py`. The `dist/WorkForce_HRMS.zip` archive includes setup instructions and excludes `.env`, databases, runtime files, and the virtual environment. Each group member can extract it, configure their own MySQL connection, and start the application.
