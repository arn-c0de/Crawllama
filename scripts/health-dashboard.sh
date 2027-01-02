#!/bin/bash
# Health Dashboard Starter Script for Linux/Mac (uv-based).

echo "============================================================"
echo "  🦙 CrawlLama Health Dashboard Starter"
echo "============================================================"
echo ""

# Run from the project directory, one level above this script
PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." && pwd )"
cd "$PROJECT_DIR" || exit 1

# uv manages the environment from pyproject.toml + uv.lock.
if ! command -v uv &> /dev/null; then
    echo "❌ [ERROR] uv is not installed!"
    echo ""
    echo "Installation guide: https://docs.astral.sh/uv/getting-started/installation/"
    echo "Then provision the environment:"
    echo "  ./setup.sh"
    echo ""
    exit 1
fi

# Relocate the venv off symlink-incapable shared folders (vboxsf/vmhgfs).
source "$PROJECT_DIR/scripts/uv-env.sh"
crawllama_setup_uv_env "$PROJECT_DIR"

echo "🚀 Starting Health Dashboard..."
echo ""

# `uv run` ensures the venv exists and matches uv.lock before launching.
uv run python scripts/health-dashboard.py

# Capture exit code
EXIT_CODE=$?

if [ $EXIT_CODE -ne 0 ]; then
    echo ""
    echo "============================================================"
    echo "❌ Dashboard exited with an error (code: $EXIT_CODE)"
    echo "============================================================"
    echo ""
    exit $EXIT_CODE
fi

echo ""
echo "============================================================"
echo "✅ Dashboard closed successfully."
echo "============================================================"
echo ""
