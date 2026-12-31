"""Unit tests for the per-interpreter requirements freezes
(change: py311-requirements-freeze).

The repo ships one pinned pip freeze per supported CPython minor:
`requirements.txt` (Python 3.12 dev box / primary prod) and
`requirements-py311.txt` (Python 3.11 hosts). Pins of compiled packages
(numpy, blis, thinc, …) are interpreter-minor specific — the live
failure that created this contract: numpy==2.5.5 frozen on 3.12 is
unresolvable on 3.11 (candidates end at 2.4.6)."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parent.parent.parent
PROD_FILE = _REPO / "requirements.txt"
PY311_FILE = _REPO / "requirements-py311.txt"

_HEADER_TARGETS = {
    "requirements.txt": "3.12",
    "requirements-py311.txt": "3.11",
}


def _pins(path: Path) -> dict[str, str]:
    """Cannonical (lowercased name) -> pin, skipping comments/blanks."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("==", " @ ", ">=", "<=", "~="):
            if sep in line:
                name = line.split(sep, 1)[0].strip().lower()
                out[name] = line
                break
        else:
            name = line.split("[", 1)[0].strip().lower()
            out[name] = line
    return out


def test_both_freezes_ship():
    assert PROD_FILE.is_file(), "requirements.txt went missing (3.12 freeze)"
    assert PY311_FILE.is_file(), (
        "requirements-py311.txt went missing — py3.11 deployment hosts "
        "(ka-ris) cannot build a venv from the repo otherwise")


@pytest.mark.parametrize("path", [PROD_FILE, PY311_FILE])
def test_freezes_parse_pin_only(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # pin-only contract: `name==ver` or the tracked direct-URL wheel
        assert any(sep in line for sep in ("==", " @ ")), \
            f"non-pinnable line in {path.name}: {line!r}"


def test_name_set_covered_per_interpreter():
    """Every package name frozen for 3.12 must also be pinned in the
    3.11 file (staleness caught); the 3.11 file MAY carry additional
    pip-resolved transitive pins (observed: newer httpx on 3.11 pulled
    httpcore2 + truststore). Versions differ per interpreter."""
    prod, py311 = _pins(PROD_FILE), _pins(PY311_FILE)
    missing = set(prod) - set(py311)
    assert not missing, (
        f"requirements-py311.txt is stale: missing {sorted(missing)} "
        "(regenerate it on python3.11)")


def test_headers_name_their_target_interpreter():
    for name, minor in _HEADER_TARGETS.items():
        text = (_REPO / name).read_text(encoding="utf-8").splitlines()[:5]
        assert any(f"PYTHON {minor}" in ln.upper() or f"{minor}" in ln
                   for ln in text), (
            f"{name} header must state its target Python minor ({minor})")
    # guardians against ambiguity: the py311 file must NOT target 3.12
    assert "PYTHON 3.12" not in PY311_FILE.read_text(
        encoding="utf-8").upper()
    assert "PYTHON 3.11" not in PROD_FILE.read_text(encoding="utf-8").upper()


def test_spacy_model_pin_identical_across_freezes():
    prod = {k: v for k, v in _pins(PROD_FILE).items() if k.startswith("de_")}
    py311 = {k: v for k, v in _pins(PY311_FILE).items()
             if k.startswith("de_")}
    assert prod and prod == py311, (
        "the spaCy model wheel is py3-none-any — the exact URL+sha256 pin "
        "must match across freezes")
