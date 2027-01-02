"""
Script to extract all functions and classes from the CrawlLama project.
Generates a complete overview of all functions, methods, and classes.
"""

import ast
from collections import defaultdict
from datetime import date
from pathlib import Path


def _first_docstring_line(node) -> str:
    """First line of a node's docstring, or an empty string."""
    return (ast.get_docstring(node) or "").split('\n')[0]


class FunctionExtractor(ast.NodeVisitor):
    """Extract functions and classes from Python AST."""
    
    def __init__(self, filename: str):
        self.filename = filename
        self.functions: list[dict] = []
        self.classes: list[dict] = []
        self.current_class = None
        
    def _record_function(self, node, is_async: bool) -> None:
        """Record a (possibly async) function definition and visit its body."""
        return_type = f" -> {ast.unparse(node.returns)}" if node.returns else ""

        self.functions.append({
            'name': node.name,
            'args': [arg.arg for arg in node.args.args],
            'return_type': return_type,
            'docstring': _first_docstring_line(node),
            'lineno': node.lineno,
            'is_async': is_async,
            'class': self.current_class
        })
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        """Visit function definition."""
        self._record_function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node):
        """Visit async function definition."""
        self._record_function(node, is_async=True)

    def visit_ClassDef(self, node):
        """Visit class definition."""
        self.classes.append({
            'name': node.name,
            'bases': [ast.unparse(base) for base in node.bases],
            'docstring': _first_docstring_line(node),
            'lineno': node.lineno
        })

        # Visit methods
        old_class = self.current_class
        self.current_class = node.name
        self.generic_visit(node)
        self.current_class = old_class


def extract_from_file(filepath: Path) -> tuple[list[dict], list[dict]]:
    """Extract functions and classes from a Python file."""
    try:
        with open(filepath, encoding='utf-8') as f:
            content = f.read()
        
        tree = ast.parse(content, filename=str(filepath))
        extractor = FunctionExtractor(str(filepath))
        extractor.visit(tree)
        
        return extractor.functions, extractor.classes
    except Exception as e:
        print(f"Error processing {filepath}: {e}")
        return [], []


def _count_totals(results: dict[str, tuple[list[dict], list[dict]]]) -> tuple[int, int, int]:
    """Return (files, functions, classes) counted over the scan results."""
    return (
        len(results),
        sum(len(funcs) for funcs, _ in results.values()),
        sum(len(classes) for _, classes in results.values()),
    )


def scan_project(root_dir: Path) -> dict[str, tuple[list[dict], list[dict]]]:
    """Scan entire project for Python files."""
    results = {}
    
    # Directories to scan
    dirs_to_scan = ['core', 'tools', 'utils', 'api', 'cli', 'arena', 'tests', 'plugins']
    
    # Also scan root level Python files
    for py_file in root_dir.glob('*.py'):
        if py_file.name.startswith('_'):
            continue
        rel_path = py_file.relative_to(root_dir)
        results[str(rel_path)] = extract_from_file(py_file)
    
    # Scan directories
    for dir_name in dirs_to_scan:
        dir_path = root_dir / dir_name
        if not dir_path.exists():
            continue
        
        for py_file in dir_path.rglob('*.py'):
            if py_file.name.startswith('_') and py_file.name != '__init__.py':
                continue
            
            rel_path = py_file.relative_to(root_dir)
            results[str(rel_path)] = extract_from_file(py_file)
    
    return results


def _write_function(out_file, func: dict, indent: str, keyword: str = "") -> None:
    """Write one function/method entry with its docstring line."""
    prefix = "async " if func['is_async'] else ""
    args_str = ", ".join(func['args'])
    out_file.write(f"{indent}- {prefix}{keyword}{func['name']}({args_str}){func['return_type']}\n")
    if func['docstring']:
        out_file.write(f"{indent}  → {func['docstring']}\n")


def generate_report(results: dict[str, tuple[list[dict], list[dict]]], output_file: Path):
    """Generate comprehensive function overview."""
    
    with open(output_file, 'w', encoding='utf-8') as out_file:
        out_file.write("=== CRAWLLAMA PROJECT - ALL FUNCTIONS & CLASSES ===\n")
        out_file.write(f"Generated on: {date.today().isoformat()}\n")
        out_file.write("Complete analysis of all functions and classes\n\n")
        
        # Count statistics
        total_files, total_functions, total_classes = _count_totals(results)
        
        out_file.write("STATISTICS:\n")
        out_file.write(f"- Files analyzed: {total_files}\n")
        out_file.write(f"- Total functions: {total_functions}\n")
        out_file.write(f"- Total classes: {total_classes}\n\n")
        out_file.write("="*80 + "\n\n")
        
        # Group by module
        modules = defaultdict(list)
        for filepath, (funcs, classes) in results.items():
            if '/' in filepath or '\\' in filepath:
                module = filepath.replace('\\', '/').split('/')[0]
            else:
                module = 'root'
            modules[module].append((filepath, funcs, classes))
        
        # Output by module
        for module in sorted(modules.keys()):
            out_file.write(f"\n## MODULE: {module.upper()}\n")
            out_file.write("="*80 + "\n\n")
            
            for filepath, funcs, classes in sorted(modules[module]):
                if not funcs and not classes:
                    continue
                
                out_file.write(f"### {filepath}\n\n")
                
                # Classes
                if classes:
                    out_file.write("**Classes:**\n")
                    for cls in classes:
                        bases = f"({', '.join(cls['bases'])})" if cls['bases'] else ""
                        out_file.write(f"  - class {cls['name']}{bases}\n")
                        if cls['docstring']:
                            out_file.write(f"    → {cls['docstring']}\n")
                    out_file.write("\n")
                
                # Functions
                if funcs:
                    out_file.write("**Functions:**\n")
                    
                    # Group by class
                    standalone = [func for func in funcs if func['class'] is None]
                    by_class = defaultdict(list)
                    for func in funcs:
                        if func['class']:
                            by_class[func['class']].append(func)
                    
                    # Standalone functions
                    for func in standalone:
                        _write_function(out_file, func, indent="  ", keyword="def ")

                    # Class methods
                    for class_name in sorted(by_class.keys()):
                        out_file.write(f"\n  **Class {class_name}:**\n")
                        for func in by_class[class_name]:
                            _write_function(out_file, func, indent="    ")

                out_file.write("\n" + "-"*80 + "\n\n")
        
        out_file.write("\n" + "="*80 + "\n")
        out_file.write("END OF ANALYSIS\n")
        out_file.write("="*80 + "\n")


def main():
    """Main entry point."""
    # Go up one level from scripts/ to project root
    project_root = Path(__file__).parent.parent
    output_file = Path(__file__).parent / "all_functions_complete.txt"
    
    print("🔍 Scanning CrawlLama project...")
    results = scan_project(project_root)

    print("📝 Generating report...")
    generate_report(results, output_file)

    print(f"✅ Report created: {output_file}")
    print("\nStatistics:")
    total_files, total_functions, total_classes = _count_totals(results)
    print(f"  Files: {total_files}")
    print(f"  Functions: {total_functions}")
    print(f"  Classes: {total_classes}")


if __name__ == "__main__":
    main()
