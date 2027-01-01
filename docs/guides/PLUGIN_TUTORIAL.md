# Plugin Development Tutorial

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [LangGraph](LANGGRAPH_GUIDE.md) | [API](API_USAGE.md#plugins--tools)

---

## Overview

A plugin is a single Python file in `plugins/` with a subclass of `Plugin`. It can add tools for the agent and commands for the CLI. [`plugins/example_plugin.py`](../../plugins/example_plugin.py) is a minimal working example.

Plugins run with the full rights of the CrawlLama process. Only enable code you have read.

## Creating a Plugin

### 1. Write the plugin file

```python
# plugins/hello_plugin.py
import logging
from collections.abc import Callable
from typing import Any

from core.plugins import Plugin

logger = logging.getLogger("crawllama")


class HelloPlugin(Plugin):
    """Simple greeting plugin."""

    version = "1.0.0"
    author = "Your Name"

    def initialize(self, config: dict[str, Any]) -> None:
        super().initialize(config)
        self.greeting = config.get("greeting", "Hello")

    def shutdown(self) -> None:
        logger.info("HelloPlugin shutdown")

    def get_tools(self) -> list[Callable]:
        return [self.greet_person]

    def get_commands(self) -> dict[str, Callable]:
        return {"greet": self.greet_command}

    def greet_person(self, query: str) -> str:
        """Greets the person named in the query."""
        return f"{self.greeting}, {query}!"

    def greet_command(self, name: str = "World") -> str:
        """CLI: /greet [name]"""
        return f"{self.greeting}, {name}!"
```

All hooks are optional. Metadata comes from the class attributes `version`, `description` (default: first docstring line), `author` and `dependencies`. You can override `get_metadata()` to return a `PluginMetadata` instead.

The file name must be a valid Python identifier and must not start with `_`. Packages and directories are not discovered.

### 2. Allow it in `config.json`

Every plugin needs an entry with its SHA-256 hash:

```bash
sha256sum plugins/hello_plugin.py
# or, on any platform:
uv run python -c "from core.plugins import plugin_sha256; print(plugin_sha256('plugins/hello_plugin.py'))"
```

```json
{
  "plugins": {
    "hello_plugin": {
      "enabled": true,
      "sha256": "<PASTE_SHA256_HERE>",
      "greeting": "Hi"
    }
  }
}
```

The whole entry is passed to `initialize()`, so plugin settings go next to `enabled` and `sha256`. Update the hash after every change to the file.

### 3. Use it

Start the CLI or the API; both load all enabled plugins at startup. In the CLI, `/plugins` lists loaded plugins, their commands and the last load errors, and `/greet Ada` runs the command. After a change, use `/restart` or `POST /plugins/{name}/reload`.

From Python:

```python
from core.plugins import get_plugin_manager

manager = get_plugin_manager()
plugin = manager.load_plugin("hello_plugin")   # None if refused
if plugin is None:
    print(manager.get_load_errors())
else:
    print(plugin.greet_person("World"))         # "Hi, World!"
    manager.unload_plugin("hello_plugin")
```

## Security Requirements (Mandatory)

1. The plugin must be listed in `config.json` under `plugins`.
2. `enabled` must be exactly `true`.
3. `sha256` must match the file. CrawlLama executes the same bytes it has hashed.
4. The REST API additionally checks plugin names against path traversal and requires the **admin** role and a CSRF token to load, unload or reload. It cannot change the `plugins` section.

If a check fails, loading is refused (`400 Bad Request` in the REST API). The reason is logged and available through `get_load_errors()`; API clients do not see it.

## Runtime Behavior

### Tools

- Tools are offered to the agent's router under their function name (lower-cased, `[a-z0-9_]`), described by the first docstring line (up to 200 characters). Write it precisely: it is what the router reads.
- The router calls a tool with the search query as its only argument. Exceptions are caught and the output is capped at 8000 characters.
- The names `web_search`, `wiki_lookup`, `rag_search`, `read_page` and `none` are reserved. Duplicates are ignored.
- The multi-hop agent asks the LLM once, after its first search, whether a plugin tool is relevant. Without loaded plugin tools there is no extra LLM call.

### Commands

- A command runs as `/<name> [args...]`. Arguments are split like in a shell and passed by position; a returned value is printed.
- Built-in commands take precedence. If two plugins register the same command, the first loaded plugin wins and a warning is logged.

### Lifecycle

- **Dependencies:** list the file names of other plugins in `dependencies`. They must be allowlisted and load first. Cycles are refused. Unloading a plugin first unloads the plugins that depend on it.
- **Isolation:** a plugin whose `initialize()` fails is not registered; its `shutdown()` and, if defined, the module function `cleanup_plugin()` still run. A plugin whose `get_tools()` or `get_commands()` raises is skipped. A broken plugin never blocks startup.
- **Module hooks:** optional functions `init_plugin()` and `cleanup_plugin()` run after the module is loaded and when it is unloaded.
- **Reload:** re-reads the configuration, loads the plugin again and restores its dependents if they are still enabled.
- **Thread safety:** synchronous commands and tools run under the manager lock, so unload and reload wait for an active call. A callable obtained from the manager returns `None` once its plugin is disabled, unloaded or replaced; fetch it again after a reload.
- **Exit:** the CLI and API unload all plugins in reverse load order (`shutdown_all()`).

The CLI reads the configuration selected with `--config` (default `config.json`).

### REST API

| Endpoint | Access |
|----------|--------|
| `GET /plugins` | Any valid key |
| `POST /plugins/{name}/load`, `/unload`, `/reload` | Admin + CSRF |

```bash
curl -X POST http://localhost:8000/plugins/hello_plugin/load \
  -H "X-API-Key: your-admin-key" \
  -H "Origin: http://localhost:8000" \
  -H "X-CSRF-Token: your-csrf-token"
```

## Example: Calling a Web API

```python
# plugins/github_plugin.py
from collections.abc import Callable
from typing import Any

import requests

from core.plugins import Plugin


class GitHubPlugin(Plugin):
    """GitHub repository search."""

    def initialize(self, config: dict[str, Any]) -> None:
        super().initialize(config)
        self.token = config.get("github_api_key")

    def get_tools(self) -> list[Callable]:
        return [self.search_repositories]

    def search_repositories(self, query: str) -> str:
        """Searches GitHub repositories by keyword and lists the most starred ones."""
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            response = requests.get(
                "https://api.github.com/search/repositories",
                headers=headers,
                params={"q": query, "per_page": 5, "sort": "stars"},
                timeout=10,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            return f"GitHub search failed: {type(exc).__name__}"
        return "\n".join(
            f"{repo['full_name']} ({repo['stargazers_count']} stars): {repo['description']}"
            for repo in response.json()["items"]
        )
```

`requests` calls follow [Tor mode](TOR_MODE.md) automatically.

## Best Practices

- Raise `ValueError` in `initialize()` when a required setting is missing; the plugin is then refused with that message.
- Return a short error text from tools and keep request URLs and credentials out of it.
- Set timeouts on network calls, and close connections and files in `shutdown()`.
- Log through `logging.getLogger("crawllama")`.
- Third-party packages must be installed in CrawlLama's environment. `dependencies` only names other plugins.

## Testing

```python
# tests/unit/test_hello_plugin.py
from plugins.hello_plugin import HelloPlugin


def test_greeting():
    plugin = HelloPlugin()
    plugin.initialize({"greeting": "Hi"})
    assert plugin.greet_person("Ada") == "Hi, Ada!"
```

## Distribution

Share the single `.py` file. Users copy it to `plugins/` and add the hash to their `config.json`. Python package entry points are not supported.

## Package Layout

| Module in `core/plugins/` | Purpose |
|---|---|
| `base.py` | `Plugin`, `PluginMetadata`, `PluginError` |
| `verification.py` | Allowlist and SHA-256 check; the only place plugin bytes are read |
| `config.py` | Reads the `plugins` section of `config.json` |
| `loader.py` | Discovery, executing verified bytes, finding the plugin class |
| `manager.py` | `PluginManager`: lifecycle, dependencies, tools and commands |
| `lifecycle.py` | Startup and shutdown shared by the CLI and API |
| `tools.py` | `PluginTool`: plugin tools under unique, router-safe names |
| `routing.py` | Lets an agent consult plugin tools |

`core.plugin_manager` is an older import path for the same classes.
