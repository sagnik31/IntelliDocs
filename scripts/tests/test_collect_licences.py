"""The Windows build's licence texts (packaging/windows/collect_licences.py)."""

import importlib.metadata
import importlib.util
import json
from pathlib import Path

import pytest

PACKAGING = Path(__file__).parents[2] / "packaging" / "windows"


@pytest.fixture
def collector():
    path = PACKAGING / "collect_licences.py"
    spec = importlib.util.spec_from_file_location("collect_licences", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path: Path, text: str = "terms") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def saved(out: Path) -> set[str]:
    return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "name",
    ["LICENSE", "LICENCE.txt", "license.md", "LICENSE.APACHE", "COPYING", "NOTICE"]
    + ["PATENTS"],
)
def test_licence_files_are_recognised(collector, name):
    assert collector.is_licence(Path(name))


@pytest.mark.parametrize(
    "name", ["license.py", "licenses.json", "notice.js", "README.md", "AUTHORS"]
)
def test_code_and_other_files_are_not(collector, name):
    assert not collector.is_licence(Path(name))


@pytest.mark.parametrize("files", [[], ["AUTHORS"]])
def test_a_package_with_no_licence_file_stops_the_build(collector, tmp_path, files):
    found = {name: write(tmp_path / name) for name in files}
    with pytest.raises(collector.MissingLicence, match="web: thing 1.0"):
        collector.save(tmp_path / "out", "web", "thing", "1.0", found)


def test_the_script_exits_with_the_missing_package(collector, tmp_path, monkeypatch):
    def missing(out):
        raise collector.MissingLicence("web: thing 1.0 has no licence file")

    monkeypatch.setattr(collector, "collect", missing)
    monkeypatch.setattr("sys.argv", ["collect", "--out", str(tmp_path / "out")])
    # A SystemExit with a message is exit code 1, which build.ps1 checks.
    with pytest.raises(SystemExit, match="thing 1.0"):
        collector.main()


def test_go_modules_keep_a_nested_packages_own_licence(
    collector, tmp_path, monkeypatch
):
    root, module = tmp_path / "goroot", tmp_path / "mod"
    write(root / "LICENSE")
    write(root / "PATENTS")
    write(module / "LICENSE", "MIT")
    write(module / "loader" / "LICENSE", "ISC")
    write(module / "unused" / "LICENSE")
    row = f"example.com/mod\tv1.2.3\t{module}\t{module}"
    replies = {
        ("env", "GOROOT"): str(root),
        ("env", "GOVERSION"): "go1.25.5",
        ("list", "-deps"): f"{row}\n{row}{'/loader'}",
    }
    monkeypatch.setattr(collector, "_go", lambda *args: replies[args[:2]])
    out = tmp_path / "out"
    assert collector.go_modules(out) == [
        "go: go go1.25.5",
        "go: example.com/mod v1.2.3",
    ]
    assert saved(out) == {
        "go/go-go1.25.5/LICENSE",
        "go/go-go1.25.5/PATENTS",
        "go/example.com_mod-v1.2.3/LICENSE",
        "go/example.com_mod-v1.2.3/loader/LICENSE",
    }
    nested = out / "go" / "example.com_mod-v1.2.3" / "loader" / "LICENSE"
    assert nested.read_text("utf-8") == "ISC"


def python_package(site: Path, name: str, files: list[str]):
    info = site / f"{name}-1.0.dist-info"
    write(info / "METADATA", f"Metadata-Version: 2.4\nName: {name}\nVersion: 1.0\n")
    for file in files:
        write(site / file)
    record = "".join(f"{file},,\n" for file in [*files, "../../Scripts/LICENSE.exe"])
    write(info / "RECORD", record)
    return importlib.metadata.PathDistribution(info)


@pytest.fixture
def python_env(tmp_path, monkeypatch):
    """Installs the given packages as the only ones this Python has."""
    write(tmp_path / "base" / "LICENSE.txt")
    monkeypatch.setattr("sys.base_prefix", str(tmp_path / "base"))

    def install(*packages):
        dists = [python_package(tmp_path / "site", *p) for p in packages]
        monkeypatch.setattr(importlib.metadata, "distributions", lambda: dists)

    return install


def test_python_packages_keep_nested_paths_and_listed_files(
    collector, tmp_path, python_env
):
    python_env(
        ("beta", ["beta/_vendor/LICENSE", "beta/license.py", "beta/__init__.py"]),
        (
            "Alpha",
            [
                "Alpha-1.0.dist-info/licenses/LICENSE",
                "Alpha-1.0.dist-info/licenses/AUTHORS",
            ],
        ),
    )
    out = tmp_path / "out"
    lines = collector.python_packages(out)
    assert lines[0].startswith("python: python 3.")
    assert lines[1:] == ["python: Alpha 1.0", "python: beta 1.0"]
    assert {p for p in saved(out) if "python/python-" not in p} == {
        "python/Alpha-1.0/Alpha-1.0.dist-info/licenses/LICENSE",
        "python/Alpha-1.0/Alpha-1.0.dist-info/licenses/AUTHORS",
        "python/beta-1.0/beta/_vendor/LICENSE",
    }


def test_a_python_package_without_a_licence_stops_the_build(
    collector, tmp_path, python_env
):
    python_env(("bare", ["bare/__init__.py"]))
    with pytest.raises(collector.MissingLicence, match="bare 1.0"):
        collector.python_packages(tmp_path / "out")


@pytest.fixture
def frontend(tmp_path):
    """A web app whose lock file and node_modules hold the given packages."""

    def build(packages: dict[str, dict], missing: tuple[str, ...] = ()) -> Path:
        folder = tmp_path / "frontend"
        packages = {
            "node_modules/tailwindcss": {"dev": True},
            "node_modules/vite": {"dev": True},
            **packages,
        }
        entries = {key: {"version": "1.0", **e} for key, e in packages.items()}
        lock = {"packages": {"": {"name": "frontend"}, **entries}}
        write(folder / "package-lock.json", json.dumps(lock))
        for key in packages:
            if key not in missing:
                write(folder / key / "LICENSE")
        return folder

    return build


def test_web_packages_skip_development_ones_but_the_two_extras(
    collector, tmp_path, frontend
):
    folder = frontend(
        {
            "node_modules/react": {},
            "node_modules/@scope/part": {},
            "node_modules/react/node_modules/cookie": {"version": "2.0"},
            "node_modules/cookie": {},
            "node_modules/eslint": {"dev": True},
            "node_modules/eslint/node_modules/vite": {"dev": True},
            "node_modules/other-os": {"optional": True},
        },
        missing=("node_modules/other-os",),
    )
    out = tmp_path / "out"
    collector.web_packages(out, folder)
    # Two versions of one package each keep their own text.
    assert saved(out) == {
        "web/@scope_part-1.0/LICENSE",
        "web/cookie-1.0/LICENSE",
        "web/cookie-2.0/LICENSE",
        "web/react-1.0/LICENSE",
        "web/tailwindcss-1.0/LICENSE",
        "web/vite-1.0/LICENSE",
    }


def test_a_web_package_that_is_not_installed_stops_the_build(
    collector, tmp_path, frontend
):
    folder = frontend({"node_modules/react": {}}, missing=("node_modules/react",))
    with pytest.raises(collector.MissingLicence, match="react isn't installed"):
        collector.web_packages(tmp_path / "out", folder)


def test_a_renamed_extra_stops_the_build(collector, tmp_path, frontend, monkeypatch):
    monkeypatch.setattr(collector, "WEB_EXTRAS", ("tailwindcss", "gone"))
    with pytest.raises(collector.MissingLicence, match="gone"):
        collector.web_packages(tmp_path / "out", frontend({}))


def test_the_kept_texts_and_the_index_are_written(collector, tmp_path, monkeypatch):
    out = tmp_path / "out"
    nothing = {"go_modules": ["go: a 1"], "python_packages": ["python: b 2"]}
    for name, lines in nothing.items():
        monkeypatch.setattr(collector, name, lambda out, lines=lines: lines)

    def web(out, frontend):
        out.mkdir()
        return ["web: c 3"]

    monkeypatch.setattr(collector, "web_packages", web)
    assert collector.collect(out) == ["go: a 1", "python: b 2", "web: c 3"]
    assert saved(out) == {"INDEX.txt", *collector.KEPT_TEXTS}
    index = (out / "INDEX.txt").read_text("utf-8")
    assert index.startswith("go: a 1\npython: b 2\nweb: c 3\n")
    assert all(name in index for name in collector.KEPT_TEXTS)
    # Every text kept in the repository is one the build ships.
    assert {p.name for p in (PACKAGING / "licenses").iterdir()} == set(
        collector.KEPT_TEXTS
    )


def test_an_existing_folder_is_never_mixed_into(collector, tmp_path):
    with pytest.raises(SystemExit, match="already exists"):
        collector.collect(tmp_path)
