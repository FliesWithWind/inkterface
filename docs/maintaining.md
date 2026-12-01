# How Inkterface is maintained

Inkterface is a hobby-scale project with one maintainer and a set of Kiro Crew agents that do the routine engineering and review work.
This page says who does what. The review and triage rules the agents follow are in [`.kiro/steering/maintainer.md`](../.kiro/steering/maintainer.md);
what they worked from when building v1 is in [`.kiro/`](../.kiro/).

## Who does what

| Who | What |
|-----|------|
| **Maintainer** ([@FliesWithWind](https://github.com/FliesWithWind)) | Final say on everything. Cuts releases, holds the firmware signing key, runs every test that needs a real panel or a Steam Machine, decides what merges. |
| **Kiro Crew Bot** ("Engineer") | Runs on [Kiro Crew](https://kiro.dev). Plans the work, splits it into tasks, hands each task to a worker session, checks the result and reports to the maintainer. |
| **Worker sessions** | Each takes one task, writes the change and its tests on a branch, runs the test suites and opens a pull request. |
| **Review session** | A separate session that did not write the change. It runs the CI-equivalent checks, reads the whole diff and posts a review. |

## How a change moves

1. A task is written down with an **acceptance check**: the condition that must be true for it to count as done (for example "the suites
   pass and the new screen renders in the emulator"). Kiro Crew tracks each task and its acceptance in a work ledger.
2. A worker implements it with tests, shows the test run, and reports. Reporting "done" is a claim, not an acceptance: the Bot checks the
   evidence against the acceptance condition.
3. A pull request is opened. CI (`pytest`, `firmware`, `plugin`) must pass.
4. A **different session** reviews it. The review comment starts with `Kiro Crew review` and ends with a verdict. The author's session
   never reviews its own work.
5. The maintainer has the final say and merges.

Reviews and triage comments are posted through the maintainer's GitHub account, so GitHub shows them under that account.
The `Kiro Crew review` and `Kiro Crew triage` prefixes mark which comments came from Kiro Crew.

## Issues and pull requests

An issue and pull request watcher runs from the maintainer's Kiro Crew on a schedule. It is not a GitHub Action: it runs only while the
maintainer's Kiro Crew is running, so a reply can take a while. It labels new issues, asks for missing details, links duplicates, and reviews
new pull requests. The same applies to the [Screen Store](https://github.com/FliesWithWind/inkterface-screens), the catalog of
community screens. Rules: [`.kiro/steering/maintainer.md`](../.kiro/steering/maintainer.md).

Security problems go to GitHub's private vulnerability reporting, not to public issues: see [SECURITY.md](../SECURITY.md).

## What stays with the human maintainer

* **Releases:** pushing tags `plugin-v*` and `fw-v*` ([RELEASING.md](RELEASING.md)).
* **The signing key:** the Ed25519 private key and the `INKTERFACE_SIGNING_KEY` secret. Agents do not touch them ([ota.md](ota.md)).
* **Hardware tests:** anything that needs the real panel or a Steam Machine. Agents use the emulator and fakes and say what that did not cover
  ([CONTRIBUTING.md](../CONTRIBUTING.md)).
* **Branch protection, the Screen Store catalog signing, and the final merge decision.**

Kiro Crew can be wrong. A review is one reader's opinion plus the CI run; the maintainer reads what matters before merging.
