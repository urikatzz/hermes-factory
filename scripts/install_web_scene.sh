#!/bin/sh
# Install the web-scene worker skill (skill text, factory_web package with the Chrome DevTools driver, capture CLI).
# Needs Google Chrome (or Chromium; FACTORY_CHROME names another binary) and Node.js 22 or newer.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
dest=${HERMES_FACTORY_SKILLS:-$HOME/.hermes/factory-skills/worker}/web-scene
if [ -e "$dest" ]; then
  echo "install_web_scene: $dest already exists; move it aside to reinstall (runtime/deploy_factory.py keeps an installed copy in sync)" >&2
  exit 1
fi
mkdir -p "$dest/scripts"
rsync -a --exclude __pycache__ --exclude install "$root/factory_web/" "$dest/factory_web/"
# the capture CLI imports factory_web from its parent directory
cp "$root/scripts/web_scene_capture.py" "$dest/scripts/"
chmod +x "$dest/scripts/web_scene_capture.py"
cap=$(printf '%s' "$dest/scripts/web_scene_capture.py" | sed 's/[|&\\]/\\&/g')
sed -e "s|python3 \${HERMES_SKILL_DIR}/scripts/web_scene_capture.py|python3 $cap|g" "$root/factory_web/install/SKILL.md" > "$dest/SKILL.md"
echo "installed $dest"
