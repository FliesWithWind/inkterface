"""docs/source-packages.md and the spec must match the code, and the examples must work as documented."""
import json
import re
from pathlib import Path

import pytest
from extlib import EXAMPLES

from inkterface_core.extsources import manager as M
from inkterface_core.extsources import sources as S
from inkterface_core.extsources.manifest import DEFAULT_INTERVAL, ICAL_PROVIDES, MAX_FIELDS, MAX_INTERVAL, MIN_INTERVAL, load_source
from inkterface_core.extsources import fetch as F
from inkterface_core.packages import sandbox as SB
from inkterface_core.screens.emulate import emulate

ROOT = Path(__file__).resolve().parents[3]
DOC = (ROOT / "docs" / "source-packages.md").read_text()
SPEC = ROOT / ".kiro" / "specs" / "source-packages"
MiB = 1024 * 1024


def test_limits_in_the_doc_match_the_code():
    assert (MIN_INTERVAL, DEFAULT_INTERVAL, MAX_INTERVAL) == (60, 900, 86400) and "60 to 86400, default 900" in DOC
    assert S.MAX_OUTPUT_BYTES == 64 * 1024 and "**64 KiB**" in DOC
    assert SB.SOURCE_TIMEOUT_S == 20.0 and "**20 s** timeout" in DOC
    assert M.MAX_ENABLED == 16 and "at most **16**" in DOC
    assert F.MAX_BYTES == 2 * MiB and F.DEFAULT_TIMEOUT_S == 15.0 and "2 MiB" in DOC and "15 s" in DOC
    assert MAX_FIELDS == 32 and "At most 32 output keys" in DOC
    from inkterface_core.extsources import ical
    assert ical.TOTAL_STEPS == 200_000 and ical.TOTAL_SECONDS == 2.0 and "200000 recurrence steps and 2 s" in DOC
    assert SB.MEMORY_MB == 512 and "memory 512 MB" in DOC and SB.MAX_RESPONSE_BYTES == MiB and "1 MiB" in DOC


def test_every_ical_output_key_is_documented():
    for k in ICAL_PROVIDES:
        assert f"`{k}`" in DOC
    for k in ("title", "start", "end", "all_day", "location", "day", "time"):
        assert f"`{k}`" in DOC


def test_doc_covers_security_model_and_workflow():
    for needle in ("not a sandbox", "sha256", "requires_sources", "--source-data", "make_package.py", "ext.<source id>", "secret", "0600",
                   "RRULE", "Not supported", "VTIMEZONE", "Developer mode", "follow-up", "revoke", "Integrate calendar",
                   "no SSRF filtering", "every other source's saved secrets", "Needs confirmation"):
        assert needle in DOC, needle


@pytest.mark.parametrize("name", ["ical-calendar", "hello-code-source"])
def test_the_source_examples_are_what_the_doc_says(name):
    pkg = load_source(EXAMPLES / name)
    assert f"decky/examples/{name}/" in DOC
    assert pkg.interval in (60, 900) and set(json.loads((EXAMPLES / name / "sample-data.json").read_text())) <= set(pkg.provides)


def test_the_calendar_example_sample_data_is_what_the_ical_source_publishes():
    sample = json.loads((EXAMPLES / "ical-calendar" / "sample-data.json").read_text())
    assert set(sample) == set(ICAL_PROVIDES)
    assert all(set(e) == {"title", "start", "end", "all_day", "location", "day", "time"} for e in sample["events"])


def test_the_preview_image_in_the_doc_is_the_emulator_output(tmp_path):
    from PIL import Image
    out = tmp_path / "p.png"
    emulate(EXAMPLES / "calendar-screen", out)
    committed = EXAMPLES / "calendar-screen" / "preview.png"
    assert "decky/examples/calendar-screen/preview.png" in DOC
    assert Image.open(out).convert("1").tobytes() == Image.open(committed).convert("1").tobytes()


# ---- the spec (.kiro/specs/source-packages) ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["requirements.md", "design.md", "tasks.md"])
def test_spec_files_exist(name):
    assert (SPEC / name).stat().st_size > 500


def test_requirements_are_ears_style_and_tasks_reference_them():
    req = (SPEC / "requirements.md").read_text()
    numbered = re.findall(r"^\d+\. (.+)$", req, re.M)
    assert len(numbered) > 40
    assert all(re.search(r"\bSHALL\b", c) for c in numbered), [c for c in numbered if "SHALL" not in c]
    tasks = (SPEC / "tasks.md").read_text()
    refs = {m for line in re.findall(r"_Requirements: ([^_]+)_", tasks) for m in re.findall(r"\d+\.\d+", line)}
    defined = set()
    for m in re.finditer(r"### Requirement (\d+):(.*?)(?=\n### |\n## |\Z)", req, re.S):
        defined |= {f"{m.group(1)}.{i}" for i in range(1, len(re.findall(r"^\d+\. ", m.group(2), re.M)) + 1)}
    assert refs <= defined, sorted(refs - defined)
    assert defined <= refs, f"requirements no task covers: {sorted(defined - refs)}"


def test_every_task_is_done():
    tasks = (SPEC / "tasks.md").read_text()
    assert not re.search(r"^\s*- \[ \] ", tasks, re.M), re.findall(r"^\s*- \[ \] .*$", tasks, re.M)
