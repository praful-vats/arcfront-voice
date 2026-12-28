"""Hand off only what changed since the agreed baseline.

Standard library only (Python 3.9+). Run from the project folder:

    python scripts/make_handoff.py            # compare with handoff/baseline.sha256, zip the changes
    python scripts/make_handoff.py baseline   # (maintainer only) record a new baseline

Output: handoff/arcfront-voice-changes.txt (plain-text bundle, attachable in chat), the same changes as a zip,
and handoff/changes.txt listing new, modified, and removed files.
Secrets are never included: .env files are skipped, and the zip holds source files only.
Line endings are normalised before hashing, so Windows CRLF and Unix LF do not count as changes.
"""
import hashlib
import pathlib
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
HANDOFF = ROOT / "handoff"
BASELINE = HANDOFF / "baseline.sha256"
ZIP_OUT = HANDOFF / "arcfront-voice-changes.zip"
CHANGES = HANDOFF / "changes.txt"
BUNDLE = HANDOFF / "arcfront-voice-changes.txt"  # plain text: attachable in chat

SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache", "logs", "eval_reports",
             ".mypy_cache", ".ruff_cache", ".arena", ".cache", "build", "dist", "handoff", ".idea", ".vscode"}
SKIP_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".mp3", ".wav", ".ogg", ".mp4", ".zip", ".pyc", ".log",
                 ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".md", ".yaml", ".yml", ".json", ".txt", ".sh", ".toml",
                 ".cfg", ".ini", ".example", ".svg", ".ps1", ".bat", ".gitignore", ".dockerignore", ""}


def skipped(rel: pathlib.PurePath) -> bool:
    if any(part in SKIP_DIRS for part in rel.parts[:-1]):
        return True
    name = rel.name
    if name == ".env" or (name.startswith(".env") and name != ".env.example"):
        return True
    return rel.suffix.lower() in SKIP_SUFFIXES


def digest(path: pathlib.Path) -> str:
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES or path.name in {".gitignore", ".dockerignore"}:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def current_files() -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if skipped(rel):
            continue
        out[rel.as_posix()] = digest(path)
    return out


def write_baseline() -> None:
    HANDOFF.mkdir(exist_ok=True)
    files = current_files()
    BASELINE.write_text("".join(f"{h}  {p}\n" for p, h in files.items()))
    print(f"baseline written: {len(files)} files -> {BASELINE.relative_to(ROOT)}")


def read_baseline() -> dict[str, str]:
    if not BASELINE.exists():
        sys.exit("No handoff/baseline.sha256 found. Copy it into the project first.")
    base: dict[str, str] = {}
    for line in BASELINE.read_text().splitlines():
        if line.strip():
            h, p = line.split("  ", 1)
            base[p] = h
    return base


def make_changes() -> None:
    base = read_baseline()
    now = current_files()
    new = sorted(p for p in now if p not in base)
    modified = sorted(p for p in now if p in base and now[p] != base[p])
    removed = sorted(p for p in base if p not in now)
    HANDOFF.mkdir(exist_ok=True)

    lines = [f"new: {len(new)}", *[f"  + {p}" for p in new],
             f"modified: {len(modified)}", *[f"  ~ {p}" for p in modified],
             f"removed: {len(removed)}", *[f"  - {p}" for p in removed]]
    CHANGES.write_text("\n".join(lines) + "\n")

    if ZIP_OUT.exists():
        ZIP_OUT.unlink()
    with zipfile.ZipFile(ZIP_OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in new + modified:
            zf.write(ROOT / p, p)
        zf.write(CHANGES, "handoff/changes.txt")

    # Plain-text bundle: every changed text file, each under a header line. Attachable in chat.
    parts = ["ARCFRONT VOICE · CHANGED FILES BUNDLE", "\n".join(lines), ""]
    binary_skipped = []
    for p in new + modified:
        path = ROOT / p
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {".gitignore", ".dockerignore"}:
            body = path.read_bytes().replace(b"\r\n", b"\n").decode("utf-8", errors="replace")
            parts += [f"===== FILE: {p} =====", body.rstrip("\n"), ""]
        else:
            binary_skipped.append(p)
    if binary_skipped:
        parts += ["===== NOT INCLUDED (binary) =====", *binary_skipped, ""]
    BUNDLE.write_text("\n".join(parts))

    size_kb = ZIP_OUT.stat().st_size / 1024
    print("\n".join(lines))
    print(f"\nbundle (attach this): handoff/arcfront-voice-changes.txt ({BUNDLE.stat().st_size / 1024:.0f} KB)")
    print(f"zip (optional): handoff/arcfront-voice-changes.zip ({size_kb:.0f} KB)")
    if BUNDLE.stat().st_size > 2 * 1024 * 1024:
        print("WARNING: bundle is over 2 MB. Attach the listed files individually instead.")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "baseline":
        write_baseline()
    else:
        make_changes()
