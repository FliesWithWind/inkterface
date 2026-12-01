---
inclusion: manual
---

# Maintainer rules: pull request review and issue triage

How Kiro Crew reviews pull requests and triages issues on this repository. How the project is run overall:
#[[file:docs/maintaining.md]]

**Why `manual`:** these rules matter only when a session is reviewing or triaging. Loading them into every coding
session would add noise, and `fileMatch` on `.github/**` would miss most reviews (they read a diff across `decky/`,
`firmware/` and `tools/`, not `.github/`). The review and triage sessions include this file by name.

## Pull request review

Review runs in a session that did not write the change. The author and the reviewer are never the same session.

1. **Run the CI-equivalent checks locally**, from a clean checkout of the PR head (commands: #[[file:CONTRIBUTING.md]]):
   `decky/scripts/vendor.sh`, `python3 -m pytest decky/tests -q`, `cd decky && npx pnpm@9 typecheck && npx pnpm@9 test && npx pnpm@9 build`,
   the firmware host tests, and `python3 tools/check_file_sizes.py`. Run `pio run -e ee05` when `firmware/` changed. Quote the
   result lines, not "tests pass".
2. **Read the full diff**, every file, including docs, fixtures and workflows. Do not review from the PR description.
3. **Tests:** new logic has tests for the normal path and its edge cases (empty, malformed, boundary, failure). A bug fix has a test
   that fails without the fix. A new behaviour with no test is a finding, not a nit.
4. **Hygiene:** no secrets or tokens, no `.env`, no absolute home paths, LAN addresses, device MACs or USB serials, no Steam
   usernames, avatars or account ids, no Wi-Fi names in screenshots, no files over 2 MB, no vendored binaries. No third-party
   trademarks or copyrighted art in assets, sample data or screenshots (made-up game titles only).
5. **Licence and notices:** any change to `LICENSE`, `THIRD_PARTY_NOTICES.md`, `decky/vendor-requirements.txt`, `assets/valve/` or a new
   dependency needs a stated licence and a matching notice. Flag a missing one.
6. **Extra scrutiny** (read line by line, and say so in the review) for anything touching signed releases or OTA: `decky/py_modules/inkterface_core/ota/`,
   `firmware.py`, `tools/release/`, `.github/workflows/*release*.yml`, `firmware/src/ee05/ota_usb.cpp`, and the bundled public key. Nothing may
   skip a signature or hash check, allow a downgrade, or install without the user's tap. Code screens (`screen.py`) get the same line-by-line read.
7. **Post a GitHub review** (comment type) whose body **starts with `Kiro Crew review`**, then: what was run and its result, findings
   (blocking first), and a verdict: `ready to merge`, `changes requested`, or `needs the maintainer` (hardware, signing, licence).
8. **Never approve your own PR.** If the review session also authored the PR, stop and ask for another session. Reviews are posted
   through the maintainer's GitHub account, so they appear as the maintainer's comments; the maintainer's merge is the approval.
9. **Merge** only when CI (`pytest`, `firmware`, `plugin`) is green on the head commit, the verdict is `ready to merge`, and the maintainer's
   rules allow it. When in doubt, leave it for the maintainer.
10. **Never** cut a release, push a tag, touch signing keys or the `INKTERFACE_SIGNING_KEY` secret, or change branch protection. Those stay
    with the human maintainer. Anything that needs a real panel or Steam Machine: say what the emulator covered and leave the rest for the maintainer.

## Issue triage

Every triage comment **starts with `Kiro Crew triage`**.

1. **Label** with exactly one of `bug`, `enhancement`, `question`, `kit-request`, `documentation`. Keep `kit-request` where the form set it.
2. **Missing information:** ask once, with this template, and do not guess:

   > Kiro Crew triage: thanks for the report. To reproduce this I need: plugin version, panel firmware version, Steam Machine / SteamOS
   > version, Decky Loader version, what you did and what you expected. A plugin log helps (remove anything private first; never paste a Steam
   > API key or Wi-Fi password).
3. **Duplicates:** link the earlier issue, add the `duplicate` label, and leave closing to the maintainer.
4. **Never close a `kit-request`.** Each one is a demand signal; the maintainer decides what to do with them.
5. **Security reports** are not discussed in public issues. Point the reporter to private vulnerability reporting (the Security tab, then
   **Report a vulnerability**, see #[[file:SECURITY.md]]), remove no evidence yourself, and tell the maintainer. Do not repeat exploit details in a comment.
6. **Questions** get an answer that links the doc that holds it (`docs/README.md` is the index). Do not promise dates or releases.
7. Be calm and short. No promises on the maintainer's behalf; the maintainer has the final say.
