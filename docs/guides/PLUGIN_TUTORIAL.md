# Plugin Development Tutorial

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

---

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [Quickstart](../getting-started/QUICKSTART.md) | [LangGraph](LANGGRAPH_GUIDE.md) | [OSINT](../osint/OSINT_USAGE.md)

---

## Introduction

CrawlLama features a flexible plugin system that allows extending functionality through custom plugins.

## Plugin Architecture

### Plugin Structure

```
plugins/
├── __init__.py
├── example_plugin.py
├── github_plugin.py
└── custom_plugin.py
```

### Base Plugin Class

All plugins inherit from the `Plugin` base class:

```python
from core.plugin_manager import Plugin, PluginMetadata

class MyPlugin(Plugin):
 def get_metadata(self) -> PluginMetadata:
 """Plugin metadata."""
 pass

 def initialize(self, config: Dict[str, Any]):
 """Initialize with config."""
 pass

 def shutdown(self):
 """Cleanup on shutdown."""
 pass

 def get_tools(self) -> List[Callable]:
 """Tools for the agent."""
 pass

 def get_commands(self) -> Dict[str, Callable]:
 """CLI commands."""
 pass
```

## Creating a Simple Plugin

### Step 1: Create Plugin File

```python
# plugins/hello_plugin.py

import logging
from typing import Dict, Any, List, Callable
from core.plugin_manager import Plugin, PluginMetadata

logger = logging.getLogger("crawllama")

class HelloPlugin(Plugin):
 """Simple hello world plugin."""

 def get_metadata(self) -> PluginMetadata:
 return PluginMetadata(
 name="HelloPlugin",
 version="1.0.0",
 description="Simple greeting plugin",
 author="Your Name",
 dependencies=[]
 )

 def initialize(self, config: Dict[str, Any]):
 logger.info("HelloPlugin initialized")
 self.greeting = config.get("greeting", "Hello")

 def shutdown(self):
 logger.info("HelloPlugin shutdown")

 def get_tools(self) -> List[Callable]:
 return [self.greet_tool]

 def get_commands(self) -> Dict[str, Callable]:
 return {
 "greet": self.greet_command
 }

 def greet_tool(self, name: str) -> str:
 """Greeting tool for agent."""
 return f"{self.greeting}, {name}!"

 def greet_command(self):
 """CLI greeting command."""
 print(f"{self.greeting} from HelloPlugin!")
```

### Step 2: Load Plugin

```python
# In main.py or interactively
from core.plugin_manager import get_plugin_manager

plugin_manager = get_plugin_manager()

# Load plugin (requires config allowlist + sha256)
plugin = plugin_manager.load_plugin("hello_plugin")

# Use tool
result = plugin.greet_tool("World")
print(result) # "Hello, World!"

# Execute command
plugin.greet_command() # "Hello from HelloPlugin!"
```

### Step 3: Configure

```json
// config.json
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

### Step 4: Add Plugin Hash

Compute the plugin file hash and copy it into `config.json`:

```bash
sha256sum plugins/hello_plugin.py
```

## Advanced Plugin: GitHub Integration

### Plugin with API Access

```python
# plugins/github_plugin.py

import requests
import logging
from typing import Dict, Any, List, Callable
from core.plugin_manager import Plugin, PluginMetadata

logger = logging.getLogger("crawllama")

class GitHubPlugin(Plugin):
 """GitHub integration plugin."""

 def get_metadata(self) -> PluginMetadata:
 return PluginMetadata(
 name="GitHubPlugin",
 version="1.0.0",
 description="GitHub API integration",
 author="CrawlLama Team",
 dependencies=[]  # Other CrawlLama plugins. Install requests in the Python environment.
 )

 def initialize(self, config: Dict[str, Any]):
 self.api_key = config.get("github_api_key")
 self.base_url = "https://api.github.com"

 if not self.api_key:
 logger.warning("GitHub API key not configured")

 logger.info("GitHubPlugin initialized")

 def shutdown(self):
 logger.info("GitHubPlugin shutdown")

 def get_tools(self) -> List[Callable]:
 return [self.get_repo_info,
 self.search_repositories,
 self.get_user_info
 ]

 def get_commands(self) -> Dict[str, Callable]:
 return {
 "gh-repo": self.repo_command,
 "gh-search": self.search_command
 }

 def get_repo_info(self, repo_name: str) -> str:
 """
 Get repository information.

 Args:
 repo_name: Repository name (owner/repo)

 Returns:
 Repository info as string
 """
 try:
 headers = {}
 if self.api_key:
 headers["Authorization"] = f"token {self.api_key}"

 url = f"{self.base_url}/repos/{repo_name}"
 response = requests.get(url, headers=headers)

 if response.status_code == 200:
 data = response.json()

 info = f"""
Repository: {data['full_name']}
Description: {data['description']}
Stars: {data['stargazers_count']}
Forks: {data['forks_count']}
Language: {data['language']}
Updated: {data['updated_at']}
URL: {data['html_url']}
 """

 return info.strip()
 else:
 return f"Error: {response.status_code}"

 except Exception as e:
 logger.error(f"GitHub API error: {e}")
 return f"Error fetching repo info: {str(e)}"

 def search_repositories(self, query: str, max_results: int = 5) -> str:
 """
 Search GitHub repositories.

 Args:
 query: Search query
 max_results: Maximum results to return

 Returns:
 Search results as string
 """
 try:
 headers = {}
 if self.api_key:
 headers["Authorization"] = f"token {self.api_key}"

 url = f"{self.base_url}/search/repositories"
 params = {
 "q": query,
 "per_page": max_results,
 "sort": "stars"
 }

 response = requests.get(url, headers=headers, params=params)

 if response.status_code == 200:
 data = response.json()
 items = data['items']

 results = []
 for repo in items:
 results.append(
 f"{repo['full_name']} ( {repo['stargazers_count']}): "
 f"{repo['description']}"
 )

 return "\n".join(results)
 else:
 return f"Error: {response.status_code}"

 except Exception as e:
 logger.error(f"GitHub search error: {e}")
 return f"Error searching repositories: {str(e)}"

 def get_user_info(self, username: str) -> str:
 """Get GitHub user information."""
 try:
 headers = {}
 if self.api_key:
 headers["Authorization"] = f"token {self.api_key}"

 url = f"{self.base_url}/users/{username}"
 response = requests.get(url, headers=headers)

 if response.status_code == 200:
 data = response.json()

 info = f"""
User: {data['login']}
Name: {data.get('name', 'N/A')}
Bio: {data.get('bio', 'N/A')}
Public Repos: {data['public_repos']}
Followers: {data['followers']}
Following: {data['following']}
Profile: {data['html_url']}
 """

 return info.strip()
 else:
 return f"Error: {response.status_code}"

 except Exception as e:
 logger.error(f"GitHub user info error: {e}")
 return f"Error fetching user info: {str(e)}"

 def repo_command(self, repo_name: str):
 """CLI command to get repo info."""
 print(self.get_repo_info(repo_name))

 def search_command(self, query: str):
 """CLI command to search repos."""
 print(self.search_repositories(query))
```

### Configuration

```json
{
 "plugins": {
 "github_plugin": {
 "enabled": true,
 "sha256": "<PASTE_SHA256_HERE>",
 "github_api_key": "your_github_token"
 }
 }
}
```

## Plugin Management

### List Plugins

```bash
# Via API (requires X-API-Key outside DEV_MODE)
curl -H "X-API-Key: your-key" http://localhost:8000/plugins
```

### Load / Unload Plugin (Admin only, CSRF required)

```bash
# Via API (admin role + X-CSRF-Token required outside DEV_MODE)
curl -X POST http://localhost:8000/plugins/github_plugin/load \
  -H "X-API-Key: your-admin-key" \
  -H "X-CSRF-Token: your-csrf-token"

curl -X POST http://localhost:8000/plugins/github_plugin/unload \
  -H "X-API-Key: your-admin-key" \
  -H "X-CSRF-Token: your-csrf-token"
```

### Unload Plugin (Python API)

```python
plugin_manager = get_plugin_manager()
plugin_manager.unload_plugin("github_plugin")
```

## Security Requirements (Mandatory)

All plugins loaded through `PluginManager` (`core/plugins/manager.py`) — including dynamic loads via `POST /plugins/{name}/load` — are **allowlisted** and **SHA-256 hash-verified** (executing the exact file bytes whose hash was checked, and caching only after initialization succeeds):

Rules:
1. A plugin **must** be present in `config.json` under `plugins`.
2. `enabled` must be `true`.
3. `sha256` must match the plugin file on disk.
4. Plugin names are additionally validated against path traversal (`api/validation.py`) and REST API load/unload require the **admin** role + CSRF token.

If any of these checks fail, loading is refused (`400 Bad Request` on the REST API).

The reason for the last refused or failed load is available via
`get_plugin_manager().get_load_errors()` (it is logged, never sent to API clients).

## Package Layout

The plugin system lives in `core/plugins/` (`core.plugin_manager` remains as a
backward-compatible import path):

| Module | Purpose |
|---|---|
| `base.py` | `Plugin`, `PluginMetadata`, `PluginError` — the contract for plugin authors |
| `verification.py` | allowlist + SHA-256 check; the only place plugin bytes are read |
| `config.py` | reads the `plugins` section of `config.json` |
| `loader.py` | discovery, executing verified bytes, finding the plugin class |
| `manager.py` | `PluginManager`: lifecycle, dependencies, tools/commands |
| `tools.py` | `PluginTool`: plugin tools under unique, router-safe names |
| `routing.py` | lets an agent consult plugin tools (one decision, one call) |

Lifecycle features:

- **Metadata from class attributes** — `version`, `description` (defaults to the
  first docstring line), `author`, `dependencies` can be set as class attributes
  instead of overriding `get_metadata()`.
- **Dependencies** are resolved before `initialize()`. Declare them in the class or
  in `get_metadata()` before initialization. All dependencies must be allowlisted.
  The manager rejects cycles and remembers the resolved dependencies until unload.
  Unloading a plugin stops its dependents first in reverse load order.
- **Isolation** — a plugin whose `initialize()` fails is never registered and its
  `cleanup_plugin()` runs; a plugin whose `get_tools()`/`get_commands()` raises is
  skipped without affecting the others.
- **Command clashes** — if two plugins register the same command, the first loaded
  wins and a warning is logged.
- **Thread safety** — synchronous commands and tools run under the manager lock.
  A concurrent unload or reload waits for an active call to finish. A callable
  obtained from the manager returns `None` if its owner is disabled, unloaded
  or replaced. Obtain fresh callables after a reload.
- `shutdown_all()` unloads everything in reverse load order.

How plugins are used at runtime:

- **API startup** loads every plugin enabled in `config.json`; a broken plugin is
  logged and skipped, it never blocks startup. API shutdown calls `shutdown_all()`.
- **Agent tools** — tools returned by `get_tools()` are offered to the agent's tool
  router under their function name (lower-cased, `[a-z0-9_]`), described by the
  first docstring line. The router calls the tool with the search query as its only
  argument; exceptions are caught and output is capped at 8000 characters. Names of
  built-in tools (`web_search`, `wiki_lookup`, `rag_search`, `read_page`) and
  duplicates are refused. Write a precise docstring: it is what the router reads.
- **Multi-hop agent** — after its initial web search the LangGraph agent asks the
  LLM once whether one of the loaded plugin tools is relevant and adds that tool's
  output to its context. Without loaded plugin tools no extra LLM call is made.
- **Reload after an update** — `POST /plugins/{name}/reload` re-reads the config
  (new `sha256`), reloads the plugin, then restores its previously loaded
  dependents if their configuration still enables them.
- **CLI** — `main.py` loads plugins from the configuration selected by `--config`
  (default `config.json`) in direct and interactive mode. It rereads that file
  on `/restart` and unloads plugins on exit. `/plugins` lists
  loaded plugins, their commands and the last load errors. Each command from
  `get_commands()` runs as `/<name> [args...]` (arguments are split shell-style
  and passed positionally); built-in commands such as `/help` always take
  precedence over plugin commands with the same name.

Compute the hash for the config with:

```python
from core.plugins import plugin_sha256
print(plugin_sha256("plugins/my_plugin.py"))
```

## Best Practices

### 1. Error Handling

```python
def get_tools(self) -> List[Callable]:
 """Always wrap tools in try/except."""
 return [self.safe_tool]

def safe_tool(self, input: str) -> str:
 try:
 # Tool logic
 result = self._process(input)
 return result
 except Exception as e:
 logger.error(f"Tool error: {e}")
 return f"Error: {str(e)}"
```

### 2. Validate Configuration

```python
def initialize(self, config: Dict[str, Any]):
 # Required settings
 required = ["api_key", "api_url"]

 for key in required:
 if key not in config:
 raise ValueError(f"Missing required config: {key}")

 self.api_key = config["api_key"]
 self.api_url = config["api_url"]
```

### 3. Clean Up Resources

```python
def shutdown(self):
 """Always cleanup resources."""
 if hasattr(self, 'connection'):
 self.connection.close()

 if hasattr(self, 'temp_files'):
 for file in self.temp_files:
 os.remove(file)
```

### 4. Use Logging

```python
import logging

logger = logging.getLogger("crawllama")

def my_function(self):
 logger.debug("Debug info")
 logger.info("Info message")
 logger.warning("Warning")
 logger.error("Error occurred")
```

## Testing

### Plugin Tests

```python
# tests/test_my_plugin.py

import pytest
from plugins.my_plugin import MyPlugin

def test_plugin_initialization():
 """Test plugin initialization."""
 config = {"setting": "value"}
 plugin = MyPlugin()
 plugin.initialize(config)

 assert plugin.enabled is True

def test_plugin_tool():
 """Test plugin tool."""
 plugin = MyPlugin()
 plugin.initialize({})

 result = plugin.my_tool("input")
 assert result is not None
```

## Deployment

### Distributing Plugins

1. **As Python Package:**
```toml
# pyproject.toml
[project]
name = "crawllama-my-plugin"
version = "1.0.0"

[project.entry-points."crawllama.plugins"]
my_plugin = "my_plugin:MyPlugin"
```

2. **As Single File:**
```bash
# Copy to plugins/ directory
cp my_plugin.py /path/to/crawllama/plugins/
```

3. **Via Git:**
```bash
git clone https://github.com/user/my-plugin plugins/my_plugin
```

## Further Resources

- [Plugin API Reference](../../wiki/Plugin-Development.md)
- [Example Plugins](../../plugins/)
- [Contributing Guide](../../CONTRIBUTING.md)
