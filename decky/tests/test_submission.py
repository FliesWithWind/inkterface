"""Public-release facts that must stay true: the author's copyright line, a prior-work disclosure limited to Valve's
Inkterface and third-party libraries, a Kiro section that links `.kiro/`, a no-hardware path and the Halloween screen link."""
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
