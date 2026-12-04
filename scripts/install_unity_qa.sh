#!/bin/sh
# Install the unity-qa worker skill (skill text, profile soul, QA hook Unity package).
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
dest=${HERMES_FACTORY_SKILLS:-$HOME/.hermes/factory-skills/worker}/unity-qa
if [ -e "$dest" ]; then
  echo "install_unity_qa: $dest already exists; move it aside to reinstall" >&2
  exit 1
fi
mkdir -p "$dest"
cp "$root/factory_unity/qa/SKILL.md" "$root/factory_unity/qa/SOUL.md" "$dest/"
rsync -a "$root/factory_unity/qa/qahook/" "$dest/qahook/"
echo "installed $dest"
