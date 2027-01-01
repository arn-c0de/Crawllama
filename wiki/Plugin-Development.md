# Plugin Development

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

A plugin is a single Python file in `plugins/` that adds tools for the agent and commands for the CLI. It only runs if `config.json` lists it with the SHA-256 hash of the file.

## Plugin Structure

Plugins inherit from `Plugin`. All methods are optional:

| Method | Purpose |
|--------|---------|
| `initialize(config)` | Receives the plugin's entry from `config.json` |
| `shutdown()` | Releases resources when the plugin is unloaded |
| `get_tools()` | List of callables for the agent. Each is called with the search query as its only argument |
| `get_commands()` | Dictionary of CLI commands (`name -> callable`) |
| `get_metadata()` | Returns `PluginMetadata`; by default built from the class attributes `version`, `description`, `author` and `dependencies` |

## Creating a Simple Plugin

### 1. Create the Plugin File

`plugins/hello_plugin.py` (the file name must be a valid Python identifier):

```python
from collections.abc import Callable
from typing import Any

from core.plugins import Plugin


class HelloPlugin(Plugin):
    """Simple greeting plugin."""

    version = "1.0.0"
    author = "Developer"

    def initialize(self, config: dict[str, Any]) -> None:
        super().initialize(config)
        self.greeting = config.get("greeting", "Hello")

    def get_tools(self) -> list[Callable]:
        return [self.greet_person]

    def get_commands(self) -> dict[str, Callable]:
        return {"greet": self.greet_person}

    def greet_person(self, query: str) -> str:
        """Greets the person named in the query."""
        return f"{self.greeting}, {query}!"
```

The first docstring line of a tool tells the agent when to use it.

### 2. Register the Plugin

Compute the hash with `sha256sum plugins/hello_plugin.py` and add the plugin to `config.json`:

```json
{
  "plugins": {
    "hello_plugin": {
      "enabled": true,
      "sha256": "your_generated_hash_here",
      "greeting": "Welcome"
    }
  }
}
```

### 3. Run It

The CLI and API load enabled plugins at startup. In the CLI, `/plugins` shows loaded plugins and load errors, and `/greet Ada` runs the command. After changing the file, update the hash and use `/restart` or the reload endpoint.

## Security Requirements

1. **Allowlist:** the plugin must be listed in `config.json` with `"enabled": true`.
2. **Hash check:** `sha256` must match the file; CrawlLama executes exactly the bytes it has checked.
3. **REST API:** `POST /plugins/{name}/load`, `/unload` and `/reload` require the **admin** role and a CSRF token. The API cannot change the `plugins` section.

Plugins run with the full rights of CrawlLama. Only enable code you have read.

## Best Practices

- Return a short error text from tools instead of raising, and set timeouts on network calls.
- Log through the `crawllama` logger.
- Close connections and files in `shutdown()`.
- Import heavy packages in `initialize()`.

The [Plugin Tutorial](https://github.com/arn-c0de/Crawllama/blob/main/docs/guides/PLUGIN_TUTORIAL.md) covers dependencies, reloading, thread safety and a web API example.

---
[Back to Home](Home.md)
