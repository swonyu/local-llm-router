#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

case "${1:-}" in
  setup) exec python3 setup_router.py ;;
  env) exec python3 setup_router.py --write-env ;;
  health) exec python3 router.py --health ;;
  help) exec python3 router.py --help ;;
  discover) echo "Configure explicit workers with ./run.sh setup." >&2; exit 2 ;;
  "") echo 'Usage: ./run.sh setup | env | health | help | "<task>" [auto|coding|research|long_context]' >&2; exit 2 ;;
esac

if (( $# > 2 )); then
  echo 'Expected a task and an optional worker mode.' >&2
  exit 2
fi
exec python3 router.py --task "$1" --mode "${2:-auto}"
