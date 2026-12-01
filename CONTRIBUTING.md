# Contributing to CAD EGD Gen Assistant

Thanks for helping. Please read this page before opening a pull request; it explains what gets merged and how.

## Ways to contribute

1. **Test on real CAD.** Run a milestone's checklist on your Solid Edge (or later SolidWorks) version and file
   a *CAD test report* issue with the exact version and any COM error text.
2. **Report pitfalls.** If an API call behaves unexpectedly, add it to `docs/solid-edge-pitfalls.md` with the
   symptom, the cause if known, and the workaround.
3. **Write code** for the open milestones in `docs/roadmap.md`.
4. **Improve the docs**, including fixing anything unclear in this file.

For anything larger than a small fix, start a thread in
[Discussions → Ideas](https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant/discussions/categories/ideas)
or comment on the issue first, so we agree on the approach before you spend time on it.

## Development setup

```bash
git clone https://github.com/hamzabaruffwala/CAD_EGD_gen_assistant
cd CAD_EGD_gen_assistant
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"                            # add ,solidedge on Windows with Solid Edge
ruff check .
pytest
```

CI runs ruff, the tests (Linux and Windows) and a package build with the fake adapter. Tests that need a real
CAD program must be marked and skipped when it is not available, so CI stays green on machines without a
licence.

## How changes reach `main`

`main` is protected. Every change, including the maintainer's, arrives through a pull request that:

* passes the **CI passed** check (lint, tests on Linux and Windows, package build);
* is **approved by a code owner** (see `.github/CODEOWNERS`), with the approval given after the last push;
* has **all review conversations resolved**;
* is merged with **squash and merge**, so `main` has a linear history with one commit per pull request.

### Signed commits

Commits on `main` must carry a verified signature. GitHub signs the squash commit itself, but it also checks
the commits on your branch, so **please sign your commits**:

* Edits made in the GitHub web editor are signed automatically.
* Locally, the simplest route is an SSH signing key:
  ```bash
  git config --global gpg.format ssh
  git config --global user.signingkey ~/.ssh/id_ed25519.pub
  git config --global commit.gpgsign true
  ```
  then add the same public key to GitHub as a **Signing key** (Settings → SSH and GPG keys). See GitHub's
  guide [About commit signature verification](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification).
* If you have already pushed unsigned commits, rebase with `git rebase --exec "git commit --amend --no-edit -S" origin/main`
  and force-push your branch.

### Pull request checklist

* One topic per pull request, with a test for the behaviour you add or fix.
* `ruff check .` and `pytest` pass locally.
* User-facing changes are noted under *Unreleased* in `CHANGELOG.md`.
* Describe how you tested it, including the CAD version if relevant.
* No CAD models, drawings or exports from real projects (see below).

## Rules for code

* **CAD-neutral first.** Logic (BOM rules, layout maths, checks) goes in `core/`, `drawing/` or `review/` and
  works on the objects in `core/model.py`. Adapters only translate to and from the CAD program.
* **SI units inside**, metres for lengths. Convert at the edges (config, display).
* **Dry run by default** for anything that changes a user's files, and return the list of changes.
* **Never overwrite a user's hand-edited drawing.** Respect `build: hand` / `build: no`.
* **No proprietary or third-party models in the repo.** Examples use synthetic parts only. `.dft`, `.par`,
  `.asm` and generated PDFs are git-ignored.
* Keep functions small and typed; `ruff check .` must pass.

## Conduct, security and licence

* Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
* Report security problems privately as described in [SECURITY.md](SECURITY.md), never in a public issue.
* By contributing you agree that your work is released under the [MIT licence](LICENSE).
