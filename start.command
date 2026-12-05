#!/bin/bash
# Takeout to OneDrive — start the app on a Mac.
# Double-click this file in Finder (or run ./start.command in Terminal).
# Each tool is looked for first (your Terminal's PATH, Homebrew, MacPorts, python.org, pyenv, conda,
# Spotlight for ExifTool); you're asked before anything is installed.
# 1. Finds Python 3.9+; if missing, installs the latest stable Python with Homebrew, or else the official python.org installer.
# 2. Finds ExifTool; if missing, installs it with Homebrew, or else from exiftool.org into ~/.takeout-onedrive/exiftool.
# 3. Starts the app (server.py) and opens it in your browser. Keep this window open while you use it.
# Nothing is deleted. Downloaded installers are kept in ~/.takeout-onedrive/downloads.

set -u
cd "$(dirname "$0")" || exit 1
# Also use the PATH your own Terminal sets up (zsh/bash profiles), so tools you installed yourself are found.
LOGIN_PATH="$("${SHELL:-/bin/zsh}" -lc 'printf %s "$PATH"' 2>/dev/null)"
export PATH="${LOGIN_PATH:+$LOGIN_PATH:}/opt/homebrew/bin:/usr/local/bin:/opt/local/bin:/Library/Frameworks/Python.framework/Versions/Current/bin:$PATH"
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_ENV_HINTS=1
TT="$HOME/.takeout-onedrive"
DL="$TT/downloads"
mkdir -p "$DL"

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
# Ask before installing: Enter installs; a path (drag the file onto this window) uses that one instead.
ask_path() {
  local reply
  printf '%s\n' "$1" >&2
  read -r -p "Press Enter to install it, or drag your own $2 file here and press Enter: " reply
  reply="${reply%\"}"; reply="${reply#\"}"; reply="${reply%\'}"; reply="${reply#\'}"; reply="${reply%% }"
  printf '%s' "${reply//\\ / }"
}
fail() { printf '\n\033[31m%s\033[0m\n' "$*"; echo; read -r -p "Press Enter to close this window." _; exit 1; }

[ "$(uname)" = "Darwin" ] || fail "start.command is for macOS. On other systems run: python3 server.py"

# The tools found last time (written at the end of this script).
saved() { [ -f "$TT/tools.json" ] && sed -n "s/.*\"$1\": \"\([^\"]*\)\".*/\1/p" "$TT/tools.json"; }

# ---------- Python ----------
PY=""
find_python() {
  local c
  for c in "${1:-}" "$(saved python)" python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /opt/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$HOME/.pyenv/shims/python3" "$HOME/miniconda3/bin/python3" "$HOME/anaconda3/bin/python3"; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 && [ "$(command -v "$c")" != "/usr/bin/python3" ]; then
      if "$c" -c 'import sys, zoneinfo; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then PY="$(command -v "$c")"; return 0; fi
    fi
  done
  # Apple's /usr/bin/python3 is only real when the Command Line Tools are installed; otherwise it pops up an installer.
  if xcode-select -p >/dev/null 2>&1 && /usr/bin/python3 -c 'import sys, zoneinfo; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY=/usr/bin/python3; return 0
  fi
  return 1
}

install_python_org() {
  say "Finding the latest stable Python on python.org…"
  local page url ver pkg
  page="$(curl -fsSL https://www.python.org/downloads/macos/)" || return 1
  # Stable installers only: pre-releases (a1, b2, rc1) don't match this pattern.
  url="$(printf '%s' "$page" | grep -oE 'https://www\.python\.org/ftp/python/3\.[0-9]+\.[0-9]+/python-3\.[0-9]+\.[0-9]+-macos11\.pkg' | sort -u | awk -F/ '{split($6,v,"."); printf "%04d%04d%04d %s\n", v[1], v[2], v[3], $0}' | sort | tail -1 | cut -d' ' -f2)"
  [ -n "$url" ] || return 1
  ver="$(basename "$(dirname "$url")")"
  pkg="$DL/$(basename "$url")"
  say "Downloading Python $ver…"
  curl -fL --progress-bar -o "$pkg" "$url" || return 1
  pkgutil --check-signature "$pkg" | grep -q "Python Software Foundation" || { echo "The installer isn't signed by the Python Software Foundation; not installing it."; return 1; }
  say "Installing Python $ver. macOS asks for your Mac password once."
  sudo installer -pkg "$pkg" -target / || return 1
}

if find_python; then
  echo "Python: $("$PY" --version) ($PY)"
else
  own="$(ask_path "Python 3.9 or newer is needed and wasn't found." python3)"
  if [ -n "$own" ] && find_python "$own"; then :
  elif command -v brew >/dev/null 2>&1; then
    say "Installing Python with Homebrew…"
    brew install python || echo "Homebrew couldn't install Python; trying the python.org installer."
  fi
  [ -n "$PY" ] || find_python || install_python_org || fail "Couldn't install Python. Install it from https://www.python.org/downloads/macos/ and run start.command again."
  [ -n "$PY" ] || find_python || fail "Python was installed but can't be found. Open a new Terminal window and run start.command again."
  echo "Python: $("$PY" --version) ($PY)"
fi

# ---------- ExifTool ----------
ET=""
find_exiftool() {
  local c
  for c in "${1:-}" "$(saved exiftool)" exiftool /opt/homebrew/bin/exiftool /usr/local/bin/exiftool /opt/local/bin/exiftool "$TT/exiftool/exiftool"; do
    [ -n "$c" ] || continue
    if command -v "$c" >/dev/null 2>&1 && "$c" -ver >/dev/null 2>&1; then ET="$(command -v "$c")"; return 0; fi
  done
  # Last try: Spotlight, for an ExifTool unpacked anywhere in your home folder.
  while IFS= read -r c; do
    if [ -x "$c" ] && [ -f "$c" ] && "$c" -ver >/dev/null 2>&1; then ET="$c"; return 0; fi
  done < <(mdfind -onlyin "$HOME" "kMDItemFSName == 'exiftool'" 2>/dev/null | head -20)
  return 1
}

install_exiftool_org() {
  say "Downloading ExifTool from exiftool.org…"
  local v tgz
  v="$(curl -fsSL https://exiftool.org/ver.txt | tr -d '[:space:]')" || return 1
  [ -n "$v" ] || return 1
  tgz="$DL/Image-ExifTool-$v.tar.gz"
  curl -fL --progress-bar -o "$tgz" "https://exiftool.org/Image-ExifTool-$v.tar.gz" || return 1
  mkdir -p "$TT/exiftool" && tar -xzf "$tgz" -C "$TT/exiftool" --strip-components 1
}

if find_exiftool; then
  echo "ExifTool: $("$ET" -ver) ($ET)"
else
  own="$(ask_path "ExifTool is needed for step 4 (Fix Date) and wasn't found." exiftool)"
  if [ -n "$own" ] && find_exiftool "$own"; then :
  elif command -v brew >/dev/null 2>&1; then
    say "Installing ExifTool with Homebrew…"
    brew install exiftool || echo "Homebrew couldn't install ExifTool; trying exiftool.org."
  fi
  [ -n "$ET" ] || find_exiftool || install_exiftool_org || fail "Couldn't install ExifTool. Install it from https://exiftool.org and run start.command again."
  [ -n "$ET" ] || find_exiftool || fail "ExifTool was installed but doesn't run."
  echo "ExifTool: $("$ET" -ver) ($ET)"
fi

# Remember what was found, so the app uses the same tools.
printf '{"python": "%s", "exiftool": "%s"}\n' "$PY" "$ET" > "$TT/tools.json"

# ---------- App ----------
say "Starting Takeout to OneDrive…"
exec "$PY" server.py "$@"
