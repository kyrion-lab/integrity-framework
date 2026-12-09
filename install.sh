#!/usr/bin/env bash
# install.sh -- install the Integrity Framework layers into Claude Code (~/.claude).
#   bash install.sh <layer>                  one layer (slug or number, see --list)
#   bash install.sh --all                    all 20 layers; a layer not built yet is announced and skipped
#   bash install.sh --list                   the layers and their units
#   bash install.sh --desinstaller <layer>   remove exactly what that layer added (also --desinstaller --all)
# The work per unit is done by the install.sh that tools/publier-couche generates. See docs/install-layers.md.
set -euo pipefail
command -v python3 >/dev/null || { echo "install.sh: python3 is required" >&2; exit 1; }
exec python3 -I "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/tools/install-layers" "$@"
