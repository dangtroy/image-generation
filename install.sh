#!/bin/bash
# Adds REMIGE Studio to an existing project folder. Your .env, scripts/ and other files are not changed.
set -euo pipefail
main() {
  local target="${1:-$HOME/Downloads/remige-nano-banana-studio}"
  local ref="${REMIGE_REF:-claude/amazing-ritchie-tr1vdi}"
  local source="${REMIGE_SOURCE:-https://codeload.github.com/dangtroy/image-generation/tar.gz/refs/heads/$ref}"

  mkdir -p "$target"; target="$(cd "$target" && pwd)"
  if [ -e "$target/studio" ] && [ ! -f "$target/studio/gemini.py" ]; then
    echo "There's already a different folder called 'studio' in $target. Rename it and run this again."; exit 1
  fi

  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  echo "Downloading REMIGE Studio..."
  curl -fsSL "$source" | tar -xz -C "$TMP" --strip-components=1
  [ -f "$TMP/studio/app.py" ] || { echo "The download was incomplete. Try again."; exit 1; }

  # Quit a running copy so the new version is the one that opens.
  pkill -f -- "-W ignore -m studio" 2>/dev/null || true
  rm -rf "$target/studio"
  cp -R "$TMP/studio" "$target/studio"
  chmod +x "$TMP/REMIGE Studio.command"
  mv -f "$TMP/REMIGE Studio.command" "$target/"
  # Keep the key and artwork out of git.
  touch "$target/.gitignore"
  [ -z "$(tail -c1 "$target/.gitignore")" ] || echo >> "$target/.gitignore"
  for entry in ".env" "library/" ".venv/"; do
    grep -qxF "$entry" "$target/.gitignore" || echo "$entry" >> "$target/.gitignore"
  done

  echo "Installed in $target"
  if [ "$(uname)" = Darwin ] && [ -z "${REMIGE_NO_OPEN:-}" ]; then open "$target/REMIGE Studio.command"; fi
}
main "$@"
