#!/bin/sh
# Starts the Photo Focus desktop app. Run  node app/setup.js  once first.
here=$(cd "$(dirname "$0")" && pwd)
if [ ! -f "$here/app/node_modules/electron/path.txt" ]; then
  echo "The app is not set up yet. Run this once:  node \"$here/app/setup.js\"" >&2
  exit 1
fi
cd "$here/app" && exec npm start -- "$@"
