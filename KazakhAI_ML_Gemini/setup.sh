#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "============================================================"
echo " Khudaferin - local environment setup (macOS / Linux)"
echo "============================================================"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
echo
echo " Setup complete! Run the project with:  ./run.sh"
echo " Run the tests with:  pip install -r requirements-dev.txt && python -m pytest -q"
echo
