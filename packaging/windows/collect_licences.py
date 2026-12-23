"""
Collects the licence text of every package the Windows build bundles into the
staged licenses folder: one folder per package, and an INDEX.txt.

    <build venv>/Scripts/python.exe collect_licences.py --out <stage>/licenses

build.ps1 runs it with the Python that froze the AI service, after npm ci. It
reads what the build used: the Go modules compiled into the three programs,
that Python's installed packages (the freezing tools included, a harmless
surplus) and the web app's packages. A package with no licence file stops the
build, so a new dependency can't ship without its text.

PostgreSQL's own licence files go to pgsql, not here (see build.ps1).
"""

import argparse
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GO_PROGRAMS = ("./cmd/server", "./cmd/intellidocsctl", "./cmd/desktop")
# Development packages that leave some of their own code in the built app:
# Tailwind's base styles, and Vite's module loader.
WEB_EXTRAS = ("tailwindcss", "vite")
# Texts that no package carries, kept in licenses/ beside this script.
KEPT_TEXTS = {
    "AGPL-3.0.txt": "PyMuPDF names this licence in one line",
    "GPL-3.0.txt": "psycopg's LGPL-3.0 is read together with it",
    "WebView2Loader.txt": "Microsoft's DLL, embedded by go-webview2",
}

_LICENCE = re.compile(r"licen[cs]e|copying|notice|patents", re.IGNORECASE)
_CODE = {
    *(".py", ".pyc", ".pyi", ".js", ".cjs", ".mjs", ".ts"),
    *(".go", ".json", ".html"),
}


class MissingLicence(Exception):
    """A bundled package has no licence file, or isn't there to be read."""


def is_licence(path: Path) -> bool:
    return bool(_LICENCE.match(path.name)) and path.suffix.lower() not in _CODE


def licences_in(folder: Path) -> dict[str, Path]:
    """The licence files directly in a folder, by name."""
    return {
        p.name: p for p in sorted(folder.iterdir()) if p.is_file() and is_licence(p)
    }


def save(out: Path, group: str, name: str, version: str, files: dict[str, Path]) -> str:
    """Copies one package's files, by relative path; returns its index line."""
    if not any(is_licence(source) for source in files.values()):
        raise MissingLicence(f"{group}: {name} {version} has no licence file")
    folder = out / group / re.sub(r"[^\w.@-]+", "_", f"{name}-{version}")
    for relative, source in files.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return f"{group}: {name} {version}"


def _go(*args: str) -> str:
    # The platform the build compiles for: it decides which modules are used.
    env = {**os.environ, "GOOS": "windows", "GOARCH": "amd64", "CGO_ENABLED": "0"}
    done = subprocess.run(
        ["go", *args],
        cwd=REPO / "backend",
        env=env,
        check=True,
        stdout=subprocess.PIPE,
    )
    return done.stdout.decode("utf-8").strip()


def go_modules(out: Path) -> list[str]:
    root = Path(_go("env", "GOROOT"))
    lines = [save(out, "go", "go", _go("env", "GOVERSION"), licences_in(root))]
    form = (
        "{{with .Module}}{{if not .Main}}"
        "{{.Path}}\t{{.Version}}\t{{.Dir}}\t{{$.Dir}}"
        "{{end}}{{end}}"
    )
    modules: dict[tuple[str, str, str], set[str]] = {}
    for row in _go("list", "-deps", "-f", form, *GO_PROGRAMS).splitlines():
        path, version, folder, package = row.split("\t")
        modules.setdefault((path, version, folder), set()).add(package)
    for (path, version, folder), packages in sorted(modules.items()):
        # The module's own files, and those of a package in it on other terms.
        files = licences_in(Path(folder))
        for package in sorted(packages):
            within = Path(package).relative_to(folder)
            for name, source in licences_in(Path(package)).items():
                files[(within / name).as_posix()] = source
        lines.append(save(out, "go", path, version, files))
    return lines


def python_packages(out: Path) -> list[str]:
    version = sys.version.split()[0]
    lines = [save(out, "python", "python", version, licences_in(Path(sys.base_prefix)))]
    found = {d.metadata["Name"]: d for d in importlib.metadata.distributions()}
    for name in sorted(found, key=str.lower):
        dist = found[name]
        files = {}
        for entry in dist.files or []:
            source = Path(dist.locate_file(entry))
            # The package's metadata can also list an AUTHORS file as part of
            # its licence.
            listed = ".dist-info/licenses/" in entry.as_posix()
            if ".." in entry.parts or not source.is_file():
                continue
            if listed or is_licence(source):
                files[entry.as_posix()] = source
        lines.append(save(out, "python", name, dist.version, files))
    return lines


def web_packages(out: Path, frontend: Path) -> list[str]:
    lock = json.loads((frontend / "package-lock.json").read_text("utf-8"))["packages"]
    extras = {f"node_modules/{name}" for name in WEB_EXTRAS}
    if gone := extras - lock.keys():
        raise MissingLicence(f"web: {sorted(gone)} not in package-lock.json")
    lines = []
    for key, entry in sorted(lock.items()):
        if not key or (entry.get("dev") and key not in extras):
            continue
        name = key.rpartition("node_modules/")[2]
        folder = frontend / key
        if not folder.is_dir():
            if entry.get("optional"):
                continue  # another platform's package: not installed or built in
            raise MissingLicence(f"web: {name} isn't installed; run npm ci")
        lines.append(save(out, "web", name, entry["version"], licences_in(folder)))
    return lines


def collect(out: Path) -> list[str]:
    if out.exists():
        raise SystemExit(f"{out} already exists")
    lines = go_modules(out) + python_packages(out)
    lines += web_packages(out, REPO / "frontend")
    kept = []
    for name, reason in KEPT_TEXTS.items():
        shutil.copyfile(HERE / "licenses" / name, out / name)
        kept.append(f"{name}: {reason}")
    index = "\n".join([*lines, "", *kept, ""])
    (out / "INDEX.txt").write_text(index, encoding="utf-8")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out
    try:
        print(f"{len(collect(out))} packages' licences in {out}")
    except MissingLicence as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
