"""Quick test to see what ddgs returns."""
import sys
from pathlib import Path

from dotenv import load_dotenv


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    if not __package__:
        sys.path.insert(0, str(root))

    from tools.web_search import DDGS, ddgs_search_proxy
    from utils.config_file import read_config
    from utils.tor_mode import TorError, verified_tor_scope

    load_dotenv(root / ".env")
    print("Testing DDGS...")

    try:
        try:
            config = read_config(root / "config.json")
        except FileNotFoundError:
            config = {}
        with verified_tor_scope(config), DDGS(proxy=ddgs_search_proxy()) as ddgs:
            results = list(ddgs.text("test", max_results=2, region="de-de"))

        print(f"\nGot {len(results)} results")
        for i, r in enumerate(results, 1):
            print(f"\n=== Result {i} ===")
            print(f"Type: {type(r)}")
            print(f"Keys: {r.keys() if isinstance(r, dict) else 'N/A'}")
            if isinstance(r, dict):
                for key, value in r.items():
                    print(f"  {key}: {value[:100] if isinstance(value, str) else value}")

    except TorError as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception as error:
        print(f"DDGS check failed ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
