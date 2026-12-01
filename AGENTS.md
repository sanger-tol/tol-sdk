<!--
SPDX-FileCopyrightText: 2026 Genome Research Ltd.

SPDX-License-Identifier: MIT
-->

# AGENTS.md

## Setup commands
- In a virtual environment run: `pip install --editable .`

## Lint commands
- Python: `tol lint`
- Licence: `tol lint --type license`

## Test environment
- Use Python 3.12.
- From the repository root, create an environment if needed: `python3.12 -m venv .venv`
- Install test and optional dependencies: `.venv/bin/python -m pip install --editable '.[all]' -r requirements-test.txt`
- Run a focused unit test: `.venv/bin/tol test -k <test_file>.py`
- Run the unit suite: `.venv/bin/tol test`
- Run the system suite: `.venv/bin/tol test --type system`
- Run the integration suite: `.venv/bin/tol test --type integration`

## Code style
- Single quotes
- Max line length 99 characters
