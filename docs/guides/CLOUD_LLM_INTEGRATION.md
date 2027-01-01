# Cloud LLM Integration Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

CrawlLama can use OpenAI, Anthropic or Groq instead of a local Ollama model. With a cloud provider, your prompts, including retrieved web and document content, are sent to that provider. In [Tor mode](TOR_MODE.md), these calls go through Tor as well.

## Supported Providers

| Provider | Default model | Other models | API key | Cost |
|----------|---------------|--------------|---------|------|
| **Ollama** (default) | `qwen3:8b` | `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b` | None | Free, local |
| **OpenAI** | `gpt-4o-mini` | `gpt-4o`, `gpt-4.1`, `gpt-4.1-mini` | `OPENAI_API_KEY` | [Paid](https://openai.com/pricing) |
| **Anthropic** | `claude-opus-4-8` | `claude-sonnet-4-6` (balanced), `claude-haiku-4-5` (fast, cheap), Claude 5 models | `ANTHROPIC_API_KEY` | [Paid](https://www.anthropic.com/pricing) |
| **Groq** | `llama-3.3-70b-versatile` | `llama-3.1-8b-instant`, `openai/gpt-oss-20b` | `GROQ_API_KEY` | [Free tier available](https://console.groq.com/) |

Any other model name of the provider works too.

---

## Setup

1. Install the provider SDK. Name every extra you use in one command, because `uv sync` removes extras that are not listed:

   ```bash
   uv sync --extra anthropic     # or: openai, groq
   ```

2. Add the key to `.env`:

   ```bash
   ANTHROPIC_API_KEY=your_key_here
   ```

3. Select the provider with `/settings` ([step by step](CLI_PROVIDER_SELECTION.md)) or in `config.json`:

   ```json
   {
     "llm": {
       "provider": "anthropic",
       "model": "claude-sonnet-4-6",
       "temperature": 0.7,
       "max_tokens": 4096
     }
   }
   ```

To go back to local inference, set `provider` to `ollama` and `model` to an installed model.

---

## Token Limits and Parameters

| Setting | Behavior |
|---------|----------|
| `max_tokens` | Maximum answer length. Untouched defaults (16000 for Ollama, 2048 for cloud providers) are replaced when the provider type changes, see [Automatic token limits](CONFIG_REFERENCE.md#automatic-token-limits) |
| `context_window` | `0` uses the value from `core/model_registry.py`. Set it for models the registry does not know |
| `temperature` | Not sent to Claude models that reject it (Opus 4.7 and later, all Claude 5 models and unknown newer models) |
| `timeout`, `max_requests_per_minute` | Only used for Ollama |

Context windows in the registry, matched by the longest model-name prefix:

| Models | Tokens |
|--------|--------|
| `gpt-4o`, `gpt-4o-mini` | 128,000 |
| `gpt-4.1`, `gpt-4.1-mini` | 1,047,576 |
| `claude-opus-4-6` to `claude-opus-4-8`, `claude-sonnet-4-6`, Claude 5 models | 1,000,000 |
| `claude-haiku-4-5` and Claude 3 models | 200,000 |
| `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` | 131,072 |
| Unknown models | OpenAI 4,096, Anthropic 200,000, Groq 32,768 (also used for `openai/gpt-oss-20b`) |

If a prompt is too long, older turns are dropped first. See [Configuration Reference](CONFIG_REFERENCE.md#1-llm--language-model-settings).

---

## Python Usage

```python
from core.cloud_llm_client import create_llm_client_from_config, get_llm_client

# By provider name: "openai", "anthropic", "groq" or "ollama"
client = get_llm_client("openai", model="gpt-4o-mini", temperature=0.7)
print(client.generate("What is the capital of France?"))
print(client.chat([{"role": "user", "content": "Hello!"}]))

# From the "llm" section of config.json
client = create_llm_client_from_config(config["llm"])
```

`OpenAIClient`, `AnthropicClient` and `GroqClient` can also be created directly. They accept `api_key`, `model`, `temperature`, `max_tokens` and `context_window`. Without `api_key`, they read the environment variable; `main.py` and the API load `.env` for you, your own scripts must call `load_dotenv()`.

Tests: `uv run pytest tests/unit/test_cloud_llm_client.py`

---

## Security

- Never commit `.env` (it is listed in `.gitignore`). In production, you can set the keys as environment variables instead.
- Rotate keys regularly and set spending limits and usage alerts: [OpenAI](https://platform.openai.com/api-keys), [Anthropic](https://console.anthropic.com/settings/keys), [Groq](https://console.groq.com/keys).

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| `API key required` / `API key not found` | Check that the variable is set without printing its value (command below). For a key saved encrypted with `--setup-keys`, the log shows a warning if it cannot be decrypted; run `--setup-keys` again |
| `package not installed` | `uv sync --extra openai` (or `anthropic`, `groq`) |
| Invalid API key | Check the key in the provider dashboard. Typical prefixes: OpenAI `sk-proj-`, Anthropic `sk-ant-`, Groq `gsk_` |
| Rate limit exceeded | Wait, or check the usage limits of your plan in the provider dashboard |

```bash
uv run python -c "from dotenv import load_dotenv; load_dotenv(); import os; print(bool(os.getenv('OPENAI_API_KEY')))"
```

Provider documentation: [OpenAI](https://platform.openai.com/docs) · [Anthropic](https://docs.anthropic.com/) · [Groq](https://console.groq.com/docs)
