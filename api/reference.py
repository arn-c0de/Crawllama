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
                f"<details><summary><code>{method.upper()} {escape(path)}</code> {summary}</summary>"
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
    :root {{ color-scheme: light dark; }}
    body {{ font: 1rem/1.5 system-ui, sans-serif; max-width: 62rem; margin: 3rem auto; padding: 0 1rem; }}
    details {{ border-bottom: 1px solid GrayText; padding: .65rem 0; }}
    summary {{ cursor: pointer; overflow-wrap: anywhere; }}
    details p {{ white-space: pre-wrap; margin: .5rem 1rem; }}
    code {{ margin-right: .4rem; }}
</style>
</head>
<body>
<main>
<h1>{title} reference</h1>
<p><a href="{spec_url}">OpenAPI schema (JSON)</a></p>
{''.join(operations)}
</main>
</body>
</html>""")
