#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
PYTHON=${PYTHON:-/usr/bin/python3}
"$PYTHON" -c 'import sys; assert sys.version_info >= (3,11); import gi; gi.require_version("Gtk","3.0"); gi.require_version("WebKit2","4.1"); from gi.repository import Gtk, WebKit2' || {
 echo "Linux requires Python 3.11+, python3-venv, python3-gi, python3-gi-cairo, gir1.2-gtk-3.0 and gir1.2-webkit2-4.1." >&2; exit 1; }
[ -x .runtime/bin/python ] || "$PYTHON" -m venv --system-site-packages .runtime
if [ ! -f .runtime/installed ]; then
  .runtime/bin/python -m pip install -r requirements.txt
  touch .runtime/installed
fi
export PYWEBVIEW_GUI=gtk
exec .runtime/bin/python -B app.py
