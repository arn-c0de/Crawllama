# Cloud LLM Provider Selection in CLI Settings

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-29 | **Last Reviewed:** 2026-12-04

## Overview

You can switch between local (Ollama) and cloud LLM providers directly from the interactive CLI `/settings` menu (`cli/settings_editor.py`).

## Usage

### 1. Open the settings menu

```bash
python main.py
```

Running `main.py` without a query starts interactive mode. In interactive mode:

```text
 /settings
```

### 2. Select the LLM category

```text
Which category do you want to change?
> llm
```

### 3. Select a provider

```text
=== LLM Settings ===

Available providers:
 • ollama - Local models (no API key required)
 • openai - OpenAI GPT models (API key required)
 • anthropic - Anthropic Claude models (API key required)
 • groq - Groq fast inference (API key required, free tier available)

LLM Provider [ollama]: groq
[OK] Provider changed: groq
Warning: Groq requires an API key.
Set GROQ_API_KEY in your .env file.
```

### 4. Select a model

When you switch providers, the CLI proposes the new provider’s default model. You can also enter a namespaced model such as `openai/gpt-oss-20b`.

Ollama:

```text
Ollama models: qwen3:8b, qwen3:4b, deepseek-r1:8b, llama3.1:8b
LLM Model [qwen3:8b]: deepseek-r1:8b
```

OpenAI:

```text
OpenAI Models: gpt-4o-mini (fast, cheap), gpt-4o, gpt-4.1, gpt-4.1-mini
LLM Model [gpt-4o-mini]: gpt-4o
```

Anthropic:

```text
Anthropic Models: claude-opus-4-8 (most capable), claude-sonnet-4-6 (balanced), claude-haiku-4-5 (fast, cheap)
LLM Model [claude-opus-4-8]: claude-sonnet-4-6
```

Groq:

```text
Groq Models: llama-3.3-70b-versatile, llama-3.1-8b-instant, openai/gpt-oss-20b
LLM Model [llama-3.3-70b-versatile]: llama-3.1-8b-instant
```

### 5. Save settings

```text
Save settings? (y/n) [y]: y
[OK] Configuration saved: config.json

Restart agent to apply changes? (y/n) [y]: y
[cyan]Reloading configuration...[/cyan]
[cyan]Reinitializing agents...[/cyan]
```

Declining the save prompt discards your edits. If saving fails, the current session keeps its settings and the CLI skips the restart.
If new agents cannot start after a successful save, the running clients keep
their previous configuration. The new settings remain on disk. Correct the
configuration and run `/restart` to try again. If you request a session save
before `/restart` and it fails, the CLI keeps the conversation open.

The CLI applies your edits to the latest contents of the file selected with `--config`. A temporary `--model` selection stays local to the session when you save unrelated settings. Saving a different model through `/model` or `/settings` ends that override.

## API Key Setup

### Method 1: `.env` file

Edit `.env` in the project root:

```bash
# OpenAI
OPENAI_API_KEY=sk-proj-your_key_here

# Anthropic
ANTHROPIC_API_KEY=sk-ant-your_key_here

# Groq
GROQ_API_KEY=gsk_your_key_here
```

### Method 2: Interactive setup

```bash
python main.py --setup-keys
```

Then follow the prompts for secure API key setup.

## Provider Comparison

| Provider | Speed | Cost | Setup | Recommended For |
|----------|-------|------|-------|-----------------|
| Ollama | Fast (local) | Free | Simple | Development, privacy-focused workflows |
| Groq | Very fast | Free tier available | API key | Production workloads focused on latency |
| Anthropic (Claude) | Fast | Paid | API key | Production workloads focused on output quality |
| OpenAI (GPT) | Fast–Medium | Paid | API key | General & complex reasoning tasks |

## Best Practices

### Choose provider by use case

- Development and testing: Ollama (`qwen3:8b`, `qwen3:4b`)
- Production with speed priority: Groq (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`)
- Production with quality priority: Anthropic (`claude-sonnet-4-6`, `claude-opus-4-8`)
- Complex tasks: OpenAI (`gpt-4o`, `gpt-4.1`) or Anthropic (`claude-opus-4-8`)

### Temperature settings

```text
Temperature (0.0-1.0) [0.7]:
```

- 0.0-0.3: Deterministic, factual responses (useful for OSINT and research)
- 0.4-0.7: Balanced output (recommended default)
- 0.8-1.0: Creative output (brainstorming and ideation)

### Context size

```text
Max Tokens / Context Size (1000-32000) [16000]:
```

- Larger context enables broader multi-source synthesis
- Cloud provider usage costs can increase with larger context windows
- RTX 3080-class hardware: 16K-32K is typically practical
- Smaller GPUs: 4K-8K is typically more stable

## Troubleshooting

### "API key not found"

1. Check `.env`:

```bash
cat .env | grep API_KEY
```

2. Verify dotenv loading:

```bash
python -c "from dotenv import load_dotenv; load_dotenv(); import os; print(os.getenv('GROQ_API_KEY'))"
```

### "Invalid API key"

1. Verify key format:
- OpenAI: `sk-proj-...`
- Anthropic: `sk-ant-...`
- Groq: `gsk_...`

2. Validate the key in the provider dashboard.

3. Do not wrap keys in quotes in `.env`:

```bash
# Incorrect
GROQ_API_KEY="gsk_..."

# Correct
GROQ_API_KEY=gsk_...
```

### Provider switch does not apply

1. Restart the agent after changing provider.
2. For cloud providers, install required SDK extras with `uv`:

```bash
uv sync --extra openai --extra anthropic --extra groq
```

## Additional Resources

- Cloud LLM integration guide: [CLOUD_LLM_INTEGRATION.md](CLOUD_LLM_INTEGRATION.md)
- API key setup and security policies: [SECURITY.md](../../SECURITY.md)
- Provider dashboards:
 - [OpenAI Platform](https://platform.openai.com/)
 - [Anthropic Console](https://console.anthropic.com/)
 - [Groq Console](https://console.groq.com/)
