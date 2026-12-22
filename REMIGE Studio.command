#!/bin/bash
# Double-click to start REMIGE Studio. The first launch installs what it needs.
cd "$(dirname "$0")" || exit 1

stop() { echo; echo "$1"; echo; read -r -p "Press Return to close." _; exit 1; }
modern() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; }

VENV=""
for dir in .venv venv; do
  if [ -x "$dir/bin/python" ] && modern "$dir/bin/python"; then VENV="$dir"; break; fi
done

if [ -z "$VENV" ]; then
  PYTHON=""
  for name in python3.13 python3.12 python3.11 python3.10 python3 python3.9 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if command -v "$name" >/dev/null 2>&1 && modern "$name"; then PYTHON="$name"; break; fi
  done
  [ -n "$PYTHON" ] || stop "Python 3.9 or newer is needed. Get it from https://www.python.org/downloads/ and open this again."
  echo "Setting up the studio. This happens once and takes about a minute."
  VENV=".venv"
  "$PYTHON" -m venv "$VENV" || stop "Couldn't set up Python. The message above says why."
fi

if ! cmp -s studio/requirements.txt "$VENV/.studio-requirements"; then
  echo "Installing what the studio needs..."
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r studio/requirements.txt \
    || stop "The install didn't finish. Check your internet connection and open this again."
  cp studio/requirements.txt "$VENV/.studio-requirements"
fi

"$VENV/bin/python" -W ignore -m studio || stop "The studio stopped unexpectedly. The message above says why."
