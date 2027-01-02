"""Render the OpenAPI reference without browser requests to third parties."""

from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse

_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def api_reference(request: Request) -> HTMLResponse:
    schema = request.app.openapi()
    operations = []
    for path, methods in sorted(schema["paths"].items()):
        for method, operation in methods.items():
            if method not in _METHODS:
                continue
            summary = escape(operation.get("summary", ""))
            description = escape(operation.get("description", ""))
            statuses = ", ".join(sorted(operation.get("responses", {})))
            operations.append(
                f"<details><summary><code><span class='method {method}'>{method.upper()}</span> {escape(path)}</code> {summary}</summary>"
                f"<p>{description}</p><p>Response codes: {escape(statuses)}</p></details>"
            )

    spec_url = escape(request.url_for("openapi").path, quote=True)
    title = escape(schema["info"]["title"])
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} reference</title>
<style>
    /* The web UI's colours; inline, because --no-ui does not serve its stylesheet. */
    :root {{ color-scheme: light dark; --bg: #fff; --text: #06203a; --muted: #4b6178; --line: #c5dbe2; --hover: #e2f5f6; --link: #00717a; }}
    @media (prefers-color-scheme: dark) {{
        :root {{ --bg: #06203a; --text: #e8edf3; --muted: #a5bacd; --line: #214a6e; --hover: #0f3355; --link: #3bd3db; }}
    }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font: 1rem/1.5 system-ui, sans-serif; }}
    header, main {{ padding: 1.5rem max(1rem, calc(50vw - 31rem)); }}
    header {{ background: #041729; color: #fff; }}
    h1 {{ margin: 0; font-size: 2rem; line-height: 1.1; letter-spacing: -.02em; }}
    header p {{ margin: .6rem 0 0; }}
    header a {{ color: #3bd3db; }}
    a:focus-visible, summary:focus-visible {{ outline: 2px solid #00bdc8; outline-offset: 2px; }}
    details {{ border-bottom: 1px solid var(--line); }}
    summary {{ padding: .65rem .25rem; cursor: pointer; overflow-wrap: anywhere; }}
    summary:hover {{ background: var(--hover); }}
    details p {{ margin: 0 0 .75rem 5.5rem; color: var(--muted); white-space: pre-wrap; overflow-wrap: anywhere; }}
    code {{ margin-right: .5rem; font-weight: 600; }}
    .method {{ display: inline-block; min-width: 4.2rem; padding: .1rem .4rem; border-radius: 3px; background: #f8a83d; color: #06203a; font-size: .8125rem; text-align: center; }}
    .get {{ background: #00bdc8; }}
    .delete {{ background: #b3261e; color: #fff; }}
    @media (max-width: 600px) {{ details p {{ margin-left: .25rem; }} }}
</style>
</head>
<body>
<header>
<h1>{title} reference</h1>
<p><a href="{spec_url}">OpenAPI schema (JSON)</a></p>
</header>
<main>
{''.join(operations)}
</main>
</body>
</html>""")
