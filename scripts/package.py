"""Package source and setup instructions without credentials, records, or virtualenvs."""
import hashlib
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
destination = root / "dist" / "WorkForce_HRMS.zip"
destination.parent.mkdir(exist_ok=True)
files = ["README.md", ".gitignore", ".env.example", "requirements.txt", "requirements-lock.txt", "requirements-media.txt", "package.json", "package-lock.json", "run.py", "vercel.json", ".vercelignore", ".python-version", "START_LOCAL.bat", "START_MYSQL.bat", "START_PHONE.bat"]
for directory in ["app", "api", "database", "docs", "migrations", "scripts", "tests"]:
    files.extend(str(path.relative_to(root)) for path in (root / directory).rglob("*")
                 if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc")
with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for relative in sorted(files):
        source = root / relative
        archive.write(source, arcname="WorkForce_HRMS/" + source.relative_to(root).as_posix())
previous_archive = destination.with_name("WorkForce_HRMS_Local_Test.zip")
if previous_archive.exists():
    previous_archive.write_bytes(destination.read_bytes())
print(f"Packaged {len(files)} source files: {destination}")
print("SHA256: " + hashlib.sha256(destination.read_bytes()).hexdigest())
