#!/bin/sh
# The photofocus command line, e.g.  ./photofocus.sh auto ~/Pictures/birthday
# Run  node app/setup.js  once first.
here=$(cd "$(dirname "$0")" && pwd)
if [ ! -x "$here/.venv/bin/python" ]; then
  echo "photofocus is not set up yet. Run this once:  node \"$here/app/setup.js\"" >&2
  exit 1
fi
exec "$here/.venv/bin/python" -m photofocus "$@"
