# Applying ELEC4 Lesson 7 and Lesson 8

Live views extend the lessons' HTTP and session handling with authenticated streaming responses. SQLAlchemy transaction events publish an opaque invalidation only after commit. SSE generators release database connections while waiting, and clients fetch server-rendered Jinja content through the same role/ownership checks as normal pages. DOM patching preserves forms and generated QR state; delegated handlers also work on newly inserted records. Heartbeats and reconnects recover time-based states and interrupted sessions.

Every role's photo upload uses `request.files`, server validation, normalized image content, SQLAlchemy persistence, and an audit entry. The account is taken from Flask-Login's `current_user`, not a posted user ID. The additive Alembic migration preserves account credentials and existing linked employee photos.

Phone attendance applies the same request lifecycle: a GET to a signed `/verify/<token>` URL renders the employee ID and current attendance without changing records. A CSRF-protected POST to `/api/phone/attendance/<token>` validates the requested Time In or Time Out, locks the employee and QR rows, and commits the server timestamp to MySQL. A signed QR grants only one attendance action for its employee; it does not log the phone into an account. Jinja renders the initial phone card, and same-origin fetch requests refresh its state and the HR attendance roster.

Automatic late detection extends that workflow in `services.py`: Time In remains valid after the assigned start, while the server compares its timestamp against the scheduled start and configurable grace period. SQLAlchemy persists independent presence/punctuality fields, exact late seconds, and decimal minutes. The additive migration backfills these fields without replacing identities or finalized payroll snapshots. Shared Jinja macros display Present and Late together, and the HR Late Employees include refreshes through the existing SSE mechanism. DTR, exports, phone receipts, Employee workspace, and authorized HR corrections use the same calculation. Payroll deductions require both an effective policy and an explicit HR selection, separate from recording attendance.

The HR camera kiosk decodes QR frames locally with the vendored jsQR library and sends only the decoded token to the existing CSRF-protected `/api/scan` route. Built-in and external webcams share the same role checks, transaction locks, single-use tokens, shift rules and post-commit live updates as USB scanners. Its receipt uses the current SQLAlchemy employee and saved server timestamp. Browser permission is requested explicitly; closing or hiding the kiosk releases camera tracks.

Effective payroll policies also store the grace treatment and HR-reviewed attendance deduction basis. Server-side validation rejects unsupported choices or missing basis before authorizing lateness/undertime. Payroll keeps recorded delay and deductible time separate, flags amounts exceeding scheduled paid duration, and saves the per-attendance calculation detail in its immutable snapshot. Jinja and fetch-rendered previews show the same policy and seconds; these controls do not decide whether a company's policy is legally applicable.

The lecture decks are used as teaching references for the HRMS requested by the user. Their standalone classroom activities are not additional requested deliverables. The project retains the Flask + SQLAlchemy + MySQL stack in the final feature document while applying the lessons' routing, templates, forms, sessions, and CRUD principles.

## Lesson 7 Introduction to Flask Application

| Concept | Implementation | Example for the system walkthrough |
| --- | --- | --- |
| Flask request, routing, view, response | `app/__init__.py`, `app/routes.py` | A GET to `/employees` selects employee data and renders the directory. |
| Multiple page routes | `dashboard()` and `page()` | `/` and `/dashboard` share the dashboard view; module routes render different content. |
| Typed dynamic variables | `get_employee(employee_id)`, `payslip(payroll_id)` | `/api/employees/<int:employee_id>` rejects non-integer IDs at routing time. |
| `redirect()` and `url_for()` | Login, logout, and templates | Successful login redirects to the role-appropriate workspace. Navigation uses generated route URLs. |
| HTTP error handlers | `http_error()` | Unknown pages show a custom 404; unauthorized role access returns 403. API errors return JSON. |
| `render_template()` with variables | Dashboard and module views | The route passes employee lists, counts, selected dates, and permissions to Jinja. |
| Jinja variables, `if`, `for`, `set` | `dashboard.html`, `modules/*.html` | Loop through real records and conditionally display role-specific controls. |
| Template inheritance | `base.html`, `module.html`, `login.html`, `dashboard.html` | Shared layout provides navigation, topbar, scripts, and page blocks. |
| Include directive | `flashes.html`, `attendance_rows.html`, module includes | Shared flash messages and attendance rows are rendered in multiple views. |
| Import and macros | `macros.html` | Reuse `icon()`, `avatar()`, `badge()`, `field()`, and `empty()`. |
| Separation of presentation and logic | `templates/` versus `services.py` | Payroll, shift resolution, and permissions run in Python; templates display results. |

## Lesson 8 Advanced Flask Application

| Concept | Implementation | Example for the system walkthrough |
| --- | --- | --- |
| GET and POST methods | `login()` handles both; mutation APIs accept POST only | GET displays a form; POST validates and saves changes. A GET never deactivates a record. |
| `request.form`, `.args`, `.method`, `.files` | Login forms, filters, request payloads, photo upload | Employee filters use query parameters; photo upload reads `request.files`. |
| Trimming and server validation | `forms.py`, `validate_form()`, `money()`, `read_date()` | Invalid email, missing fields, invalid dates, and non-finite amounts are rejected on the server. Passwords are preserved exactly. |
| Flask-WTF and WTForms | `LoginForm`, `EmployeeForm`, `LeaveForm` | `DataRequired`, `Length`, `Email`, `NumberRange`, `Regexp`, date fields, select fields. |
| `form.hidden_tag()` and CSRF | Login template; global `CSRFProtect` | Login includes the hidden token. Other forms and JSON requests send a validated CSRF header. |
| Validation feedback | Field error macros, flashes, API error messages | A bad email or an overlapping request produces visible feedback. |
| Static files and `url_for('static', ...)` | `static/style.css`, `app.js`, local SVG assets | The browser gets local assets without a CSS or JavaScript CDN dependency. |
| MySQL database integration | `DATABASE_URL` in `.env`, `db.init_app(app)` | XAMPP MySQL stores the application's normalized tables. SQLite is limited to isolated automated tests. |
| Parameterized SQL | SQLAlchemy expressions and bound parameters | Employee IDs and user input are bound values; they are not concatenated into SQL strings. |
| Fetching data | `db.session.scalar()` and `.scalars().all()` | Fetch one employee for editing or a filtered list for the directory. |
| Commit and resource lifecycle | `db.session.commit()` and Flask-SQLAlchemy teardown | Mutations are committed; request teardown returns database connections to the pool. |
| Flash messages | Login/logout and `flashes.html` | Feedback survives the redirect and appears once. |
| Sessions and a strong secret | Flask-Login and configured signed Flask sessions | Login persists across requests; logout clears the session; inactive users cannot authenticate. |
| CRUD | Employee create/read/update/deactivate, shifts, leave, payroll | Deactivation preserves HR history. Passwords are hashed and are never displayed in tables. |

The lesson demonstrates `flask_mysqldb` cursors. This application uses SQLAlchemy with PyMySQL, as explicitly selected in the feature reference. Both connect Flask to MySQL and perform parameterized operations, fetches, and commits. No second, conflicting database layer is introduced. The README shows the XAMPP configuration and migration commands.

The classroom's sample secrets and plaintext password storage are examples of concepts. The HRMS uses environment configuration, password hashing, server-side role checks, and POST requests with CSRF protection for changes.

## Extended HR workflows

The report preview and CSV/PDF downloads share validated GET filters and one SQLAlchemy query builder. Joined employee loading avoids a query per export row; attendance grouping and payroll JSON-net aggregation compute summaries in the database without reading full payslip snapshots. Jinja renders the same selected scope and escapes table values. The live view reuses this context under its existing HR role checks. Structured payroll configuration inputs convert displayed percentages to the existing API values; server validation remains authoritative. Cancelled overtime resubmission retains prior review details in audit and runs through the original attendance and payroll transaction locks.

The DTR and approval modules reuse Lesson 7 routes, Jinja inheritance, includes and role-aware loops. Lesson 8 GET filters drive server-side history search and pagination. CSRF-protected POST routes validate request ownership, written reasons and state transitions, then commit approved overtime, corrections, leave decisions and future schedule changes with audit records and notifications. Employee transaction locks coordinate these changes with payroll finalization. The same views participate in existing commit-driven live updates.

Payroll configurations have effective dates and immutable calculation snapshots. Backup and empty-database restore use local Flask CLI commands, SQLAlchemy transactions, schema validation and checksums. They remain local administrative operations rather than browser uploads.

Payroll cutoff validation and calendar allocation live in `payroll_periods.py`, keeping business calculations separate from Jinja forms. Server validation rejects cross-half/cross-month dates and blocks finalizing arbitrary partial cutoffs. Previews, saved JSON snapshots, and payslips explain prorated paid dates. Employee row locks and checks of every overlapping payroll protect concurrent saves and legacy partial records.

`DefaultShiftHistory` extends the SQLAlchemy relationships with future effective dates, reasons, and audit entries. Dated assignments override the effective default; DTR and leave creation share the same batched resolver. An additive Alembic migration preserves current defaults as baselines. The test suite freezes fixture clocks and checks leap-year/month-end boundaries instead of relying on the developer computer's current date, while query-count tests verify constant database work across 125 and 525 employees.
