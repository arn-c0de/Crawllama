"""Quick test to see what ddgs returns."""
import traceback

from ddgs import DDGS


def main() -> None:
    print("Testing DDGS...")

    try:
        with DDGS() as ddgs:
            results = list(ddgs.text("test", max_results=2, region="de-de"))

        print(f"\nGot {len(results)} results")
        for i, r in enumerate(results, 1):
            print(f"\n=== Result {i} ===")
            print(f"Type: {type(r)}")
            print(f"Keys: {r.keys() if isinstance(r, dict) else 'N/A'}")
            if isinstance(r, dict):
                for key, value in r.items():
                    print(f"  {key}: {value[:100] if isinstance(value, str) else value}")

    except Exception as e:
        print(f"Error: {e}")
        traceback.print_exc()


if __name__ == "__main__":
    main()
