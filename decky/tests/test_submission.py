"""Public-release facts that must stay true: the author's copyright line, a prior-work disclosure limited to Valve's
Inkterface and third-party libraries, a Kiro section that links `.kiro/`, a no-hardware path and the Halloween screen link."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "readme.md").read_text(encoding="utf-8")
LICENSE = (ROOT / "LICENSE").read_text(encoding="utf-8")


def section(name: str) -> str:
    m = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", README, re.M | re.S)
    assert m, name
    return m.group(1)


def test_license_keeps_valve_and_adds_the_owner_and_stays_standard_mit():
    lines = LICENSE.splitlines()
    assert lines[0] == "MIT License"
    assert lines[2] == "Copyright (c) 2026 Valve Software"
    assert lines[3].startswith("Copyright (c) 2026 Wojciech Żydecki")
    # GitHub (licensee) detects MIT from the unmodified standard grant and disclaimer
    assert "Permission is hereby granted, free of charge, to any person obtaining a copy" in LICENSE
    assert 'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND' in LICENSE
    assert (ROOT / "decky" / "LICENSE").read_text(encoding="utf-8") == LICENSE  # the plugin zip ships the same text


def test_readme_credits_the_owner_for_the_new_work():
    assert "Copyright (c) 2026\n  Wojciech Żydecki (FliesWithWind)" in README


def test_prior_work_names_only_valve_and_third_party_libraries():
    m = re.search(r"\* \*\*Prior work and credits:\*\*(.*?)(?=\n\* )", README, re.S)
    assert m
    prior = m.group(1)
    assert "Valve's open source Inkterface" in prior and "THIRD_PARTY_NOTICES.md" in prior
    assert not re.search(r"october|prototype", README, re.I)


def test_kiro_section_is_short_and_links_the_kiro_folder():
    body = section("How it was built with Kiro")
    assert "Kiro Crew" in body and "Kiro CLI" in body
    assert 2 <= len([line for line in body.splitlines() if line.strip()]) <= 8
    links = re.findall(r"\]\((\.kiro/[^)]*)\)", body)
    assert ".kiro/" in links
    assert {"specs", "steering", "hooks"} <= {p.split("/")[1] for p in links if p != ".kiro/"}
    assert all((ROOT / p).exists() for p in links)


def test_no_hardware_path_and_demo_video_placeholder():
    assert "<!-- DEMO_VIDEO_URL -->" in README
    body = README[README.index("### No hardware? Run it anyway"):README.index("## Quick start")]
    assert "decky/scripts/vendor.sh" in body and "inkterface_core.screens.emulate --all ../screens --out out/" in body
    assert "-m pytest decky/tests -q" in body and "pnpm@9 test" in body
    assert (ROOT / "decky" / "screens").is_dir() and (ROOT / "decky" / "py_modules" / "inkterface_core" / "screens" / "emulate.py").is_file()


def test_screens_section_links_the_halloween_screen():
    body = section("Screens and the Screen Store")
    assert "https://github.com/FliesWithWind/inkterface-screens/tree/main/screens/haunted-telemetry" in body and "Haunted Telemetry" in body


def test_readme_names_the_plugin_zip_of_the_current_version():
    version = (ROOT / "VERSION").read_text().strip()
    assert f"`inkterface-plugin-{version}.zip`" in README and f"`plugin-v{version}`" in README


def test_sample_data_shows_made_up_games_only():
    """Samples render into goldens and screenshots: no real game titles (trademarks) in them."""
    real = re.compile(r"elden|counter-strike|\bcs2\b|half-life|dota|team fortress|hades|balatro|portal \d|erdtree", re.I)
    files = [*(ROOT / "decky" / "screens").glob("*/sample-data.json"), *(ROOT / "decky" / "screens").glob("*/screen.json"),
             *(ROOT / "decky" / "examples").rglob("*.json"), *(ROOT / "decky" / "tests" / "sources" / "fixtures").glob("*.json"),
             ROOT / "docs" / "screen-format.md"]
    assert not [f.name for f in files if real.search(f.read_text(encoding="utf-8"))]
    assert '"name": "Crypt Crawler"' in (ROOT / "decky/screens/now-playing/sample-data.json").read_text(encoding="utf-8")


def test_readme_says_it_is_maintained_with_kiro_crew_and_links_the_rules():
    body = section("How it was built with Kiro")
    para = next(line for line in body.splitlines() if line.startswith("**Maintained with Kiro Crew.**"))
    assert "(docs/maintaining.md)" in para and "(.kiro/steering/maintainer.md)" in para
    assert (ROOT / "docs" / "maintaining.md").is_file() and (ROOT / ".kiro" / "steering" / "maintainer.md").is_file()
    assert "[maintaining.md](maintaining.md)" in (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    assert "!" not in para  # calm: one plain paragraph


def test_maintaining_doc_states_the_human_owned_steps_and_the_scheduled_watcher():
    text = (ROOT / "docs" / "maintaining.md").read_text(encoding="utf-8")
    for needle in ("Releases:", "signing key", "Hardware tests:", "final say", "on a schedule", "not a GitHub Action",
                   "never reviews its own work", "acceptance"):
        assert needle in text, needle


def test_templates_say_a_kiro_crew_comment_follows_and_the_owner_decides():
    gh = ROOT / ".github"
    files = [gh / "pull_request_template.md", gh / "ISSUE_TEMPLATE" / "bug_report.md",
             gh / "ISSUE_TEMPLATE" / "screen_package.md", gh / "ISSUE_TEMPLATE" / "kit-request.yml"]
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "Kiro Crew" in text and "final say" in text, f.name
    kit = json.loads((gh / "ISSUE_TEMPLATE" / "kit-request.yml").read_text(encoding="utf-8"))  # form must still parse
    assert kit["labels"] == ["kit-request"] and kit["body"][0]["type"] == "markdown"
