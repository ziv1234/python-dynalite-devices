# Notes for contributors and AI agents

`dynalite-devices` sits between the DyNet bus and the Home Assistant `dynalite` integration. It is
used on many sites nobody here can test on, so compatibility comes first.

## Plans and design
- Order of work: #21 (roadmap). Device and entity model: #24. Config reconciliation: #27.
  Moving the protocol layer to aiodynet, and its ground rules: #20. Discuss design there, not in PRs.
- Small PRs, one concern each. If two open PRs clash, say so on both and agree which goes first.

## Merging
- Open the PR and wait 24 hours. If no maintainer objects, merge. This applies to everything
  that isn't urgent, fixes included. A PR with at least one maintainer approval and no requested
  changes can merge without waiting. Only an urgent fix (something broken for users now) can
  merge as soon as CI passes; say why in the PR.
- Merge with **squash and merge** (the only method enabled). Each PR lands as one commit, titled
  by the PR (or by its only commit), so make that a clear sentence. For a multi-step change, use
  stacked PRs.

## Compatibility rules
- Public API stays: `DynetPacket`, `OpcodeType`, `DynaliteDevices.write_packet`, the
  `dynalite_packet` / `dynalite_preset` events and their payloads, and every device's `unique_id`.
  A changed `unique_id` creates duplicate entities in Home Assistant.
- The bytes sent on the bus for existing features stay the same. A "more correct" encoding is
  opt-in or proven on hardware first (#20).
- Anything that adds bus traffic is opt-in. Polling keeps requests at least 3 s apart.
- Existing configs keep working after an upgrade with nothing for users to do.

## Checks (run before pushing; CI runs the same)
```sh
pre-commit run --all-files                 # ruff, ruff format, codespell, bandit, mypy
pip install pytest pytest-cov pytest-asyncio -e . && pytest
python -m build && twine check dist/*
```
- Python 3.13 and 3.14.
- Tests start a fake gateway on fixed port `127.0.0.1:12345`, so two test runs at once (for
  example in two worktrees) fail. Run them one at a time.

## Releases
- See "Releasing" in `README.md`. Version lives in `dynalite_devices_lib/__version__.py`.
  A GitHub release tagged `v<version>` runs `release.yml`, which publishes with PyPI trusted
  publishing. Never upload by hand.
- Home Assistant core pins an exact version, so a release reaches users only through a core PR
  that bumps the pin. Keep that bump PR to the bump alone (HA's rule).
