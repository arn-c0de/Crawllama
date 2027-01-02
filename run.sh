#!/bin/bash
# CrawlLama Run Script - Linux/macOS
# Runs CrawlLama via uv (auto-syncs the environment from uv.lock).

if ! command -v uv &> /dev/null; then
    echo "ERROR: uv is not installed!"
    echo "Installation guide: https://docs.astral.sh/uv/getting-started/installation/"
    echo "Then run ./setup.sh to provision the environment."
    echo ""
    exit 1
fi

# Relocate the venv off symlink-incapable shared folders (vboxsf/vmhgfs).
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
source "$SCRIPT_DIR/scripts/uv-env.sh"
crawllama_setup_uv_env "$SCRIPT_DIR"

# Run from the project directory, wherever the script was called from.
cd "$SCRIPT_DIR" || exit 1

# `uv run` ensures the venv exists and matches uv.lock before launching.
exec uv run python main.py "$@"
