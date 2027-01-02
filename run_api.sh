#!/bin/bash
# CrawlLama API Server - Linux/macOS
# Runs the FastAPI server via uv (auto-syncs the environment + the `api` extra).
# Options are passed on to app.py: ./run_api.sh --no-ui starts the REST API only.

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

echo "========================================"
echo "CrawlLama API Server"
echo "========================================"
echo "Starting FastAPI server..."
# app.py reads the port from CRAWLLAMA_PORT, then PORT, then 8000.
API_PORT="${CRAWLLAMA_PORT:-${PORT:-8000}}"
case " $* " in
    *" --no-ui "*) echo "Web UI:            off (--no-ui)" ;;
    *)             echo "Web UI:            http://localhost:$API_PORT/  (turn off with --no-ui)" ;;
esac
echo "API Documentation: http://localhost:$API_PORT/docs"
echo ""
echo "Press Ctrl+C to stop the server"
echo "========================================"
echo ""

# --extra api ensures fastapi/uvicorn/starlette are present regardless of how
# the environment was last synced.
exec uv run --extra api python app.py "$@"
