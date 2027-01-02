"""Test Collector - Discovers and parses test files."""

import ast
import glob
import os
from pathlib import Path
from typing import Any

# Category folders below the test directory, in discovery order
CATEGORY_DIRS = ('unit', 'integration', 'osint', 'quality', 'robustness', 'multihop', 'security', 'arena', 'other')


class TestCollector:
    """Discovers and collects all test files in the project."""

    __test__ = False  # Also imported into pytest modules under its original name.

    def __init__(self, test_dir: str = "tests"):
        """
        Initialize TestCollector.

        Args:
            test_dir: Directory containing test files (default: "tests")
        """
        self.test_dir = Path(test_dir)
        self.categories = {
            'unit': ['cache', 'llm_client', 'rate_limiter', 'domain_blacklist', 'safe_fetch'],
            'integration': ['integration', 'web_search'],
            'osint': ['osint', 'ddgs', 'social_intel', 'social'],
            'quality': ['hallucination', 'hallu', 'quality', 'scoring'],
            'robustness': ['robustness', 'error_simulation', 'fallback_manager'],
            'multihop': ['multihop_reasoning'],
            'security': ['security', 'ssrf', 'xss', 'prompt_injection', 'path_traversal', 'api_key']
        }

    def discover_tests(self) -> list[dict[str, Any]]:
        """
        Discover all test files in the test directory and subdirectories.

        Returns:
            List of test file information dictionaries
        """
        if not self.test_dir.exists():
            return []

        test_files = []
        
        # Main test directory first, then the category folders
        search_dirs = [self.test_dir] + [self.test_dir / subdir for subdir in CATEGORY_DIRS]
        for directory in search_dirs:
            if not directory.exists():
                continue
            for filepath in glob.glob(str(directory / "test_*.py")):
                if 'Kopie' in filepath or filepath.endswith('~'):
                    continue
                try:
                    test_info = self._parse_test_file(filepath)
                    if test_info:
                        test_files.append(test_info)
                except Exception as e:
                    print(f"Error parsing {filepath}: {e}")

        return sorted(test_files, key=lambda x: x['category'])

    def _parse_test_file(self, filepath: str) -> dict[str, Any] | None:
        """
        Parse a test file and extract test functions.

        Args:
            filepath: Path to test file

        Returns:
            Dictionary with test file information, or None if unparsable
        """
        try:
            with open(filepath, encoding='utf-8') as f:
                content = f.read()
                tree = ast.parse(content)
        except Exception:
            return None

        # Extract test functions
        functions = []

        def collect(nodes, class_path: tuple[str, ...]) -> None:
            for node in nodes:
                if isinstance(node, ast.ClassDef):
                    collect(node.body, class_path + (node.name,))
                elif (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                      and node.name.startswith('test_')):
                    functions.append({
                        'name': node.name,
                        # pytest node id below the file: a method needs its
                        # class ("TestX::test_y"), or pytest cannot find it
                        'node_id': '::'.join(class_path + (node.name,)),
                        'docstring': ast.get_docstring(node) or '',
                        'line': node.lineno
                    })

        collect(tree.body, ())

        # Extract module docstring
        module_docstring = ast.get_docstring(tree)

        filename = os.path.basename(filepath)

        return {
            'file': filepath,
            'filename': filename,
            'module_name': filename.replace('.py', ''),
            'functions': functions,
            'category': self._categorize(filename, filepath),
            'docstring': module_docstring or '',
            'function_count': len(functions)
        }

    def _categorize(self, filename: str, filepath: str | None = None) -> str:
        """
        Categorize a test file based on its directory or name.

        Args:
            filename: Name of the test file
            filepath: Full path to the test file (optional)

        Returns:
            Category name
        """
        # First check if file is in a category subdirectory
        if filepath:
            # Prefer the nearest category, ignoring unrelated checkout parents.
            for parent in Path(filepath).parents:
                if parent == self.test_dir:
                    break
                if parent.name in CATEGORY_DIRS:
                    return parent.name
        
        # Fall back to filename-based categorization
        filename_lower = filename.lower()

        for category, keywords in self.categories.items():
            if any(keyword in filename_lower for keyword in keywords):
                return category

        return 'other'

    def get_category_summary(self, test_files: list[dict[str, Any]]) -> dict[str, int]:
        """
        Get summary of test files by category.

        Args:
            test_files: List of test file information

        Returns:
            Dictionary with category counts
        """
        summary: dict[str, int] = {}
        for test in test_files:
            category = test['category']
            summary[category] = summary.get(category, 0) + 1

        return summary

    def get_total_test_count(self, test_files: list[dict[str, Any]]) -> int:
        """
        Get total number of test functions across all files.

        Args:
            test_files: List of test file information

        Returns:
            Total number of test functions
        """
        return sum(test['function_count'] for test in test_files)


if __name__ == "__main__":
    # Test the collector
    collector = TestCollector()
    tests = collector.discover_tests()

    print(f"Found {len(tests)} test files")
    print(f"Total test functions: {collector.get_total_test_count(tests)}")
    print("\nCategory summary:")
    for category, count in collector.get_category_summary(tests).items():
        print(f"  {category}: {count} files")

    print("\nTest files:")
    for test in tests:
        print(f"  {test['filename']} ({test['category']}) - {test['function_count']} tests")
