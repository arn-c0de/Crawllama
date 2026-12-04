# Cloud LLM Integration Guide

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2026-12-04 | **Last Reviewed:** 2026-12-04

CrawlLama supports cloud-based LLM providers in addition to local Ollama models. All cloud provider extras include `httpx[socks]`, so outbound cloud LLM calls automatically route through Tor when Tor mode (`TOR_MODE=1` or `tor.enabled=true`) is active.

## Supported Providers

| Provider | Default Model | Other Common Models | Speed | Cost | API Key Required |
|----------|---------------|---------------------|-------|------|------------------|
| **Ollama** (default) | `qwen3:8b` | `qwen3:4b`, `deepseek-r1:8b`, `llama3.1:8b`, `mistral:7b` | Fast (local) | Free | No |
| **OpenAI** | `gpt-4o-mini` | `gpt-4o`, `gpt-4.1`, `gpt-4.1-mini` | Fast | Paid | Yes (`OPENAI_API_KEY`) |
| **Anthropic** | `claude-opus-4-8` | `claude-sonnet-4-6`, `claude-haiku-4-5` | Fast | Paid | Yes (`ANTHROPIC_API_KEY`) |
| **Groq** | `llama-3.3-70b-versatile` | `llama-3.1-8b-instant`, `openai/gpt-oss-20b` | Very Fast | Free tier available | Yes (`GROQ_API_KEY`) |

---

## Quick Start

### 1. Install Cloud Provider Libraries

Cloud providers are declared as optional extras in `pyproject.toml`. Install the desired ones with `uv sync --extra <name>`:

```bash
# For OpenAI
uv sync --extra openai

# For Anthropic
uv sync --extra anthropic

# For Groq
uv sync --extra groq

# Or install all at once
uv sync --extra openai --extra anthropic --extra groq
```

Equivalent pip installs:

```bash
pip install "openai>=2.32.0"
pip install "anthropic>=0.96.0"
pip install "groq>=1.2.0"
```

### 2. Add API Keys to `.env`

Copy `.env.example` to `.env` and add your API keys:

```bash
# OpenAI
OPENAI_API_KEY=sk-proj-your_key_here

# Anthropic
ANTHROPIC_API_KEY=sk-ant-your_key_here

# Groq
GROQ_API_KEY=gsk_your_key_here
```

### 3. Configure Provider in `config.json`

Edit the `llm` section in `config.json` (or use `/settings` in the CLI):

```json
{
  "llm": {
    "provider": "openai",
    "model": "gpt-4o-mini",
    "temperature": 0.7,
    "max_tokens": 4096
  }
}
```

---

## Configuration Examples

### OpenAI GPT Models

```json
{
  "llm": {
    "provider": "openai",
    "model": "gpt-4o-mini",
    "temperature": 0.7,
    "max_tokens": 4096
  }
}
```

**Recommended Models:**
- `gpt-4o-mini` - Fast, cost-effective (default)
- `gpt-4o` - Balanced general-purpose
- `gpt-4.1` / `gpt-4.1-mini` - Strong coding and instruction following

**Pricing:** See [OpenAI Pricing](https://openai.com/pricing)

---

### Anthropic Claude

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

**Recommended Models:**
- `claude-opus-4-8` - Most capable (default in `AnthropicClient`)
- `claude-sonnet-4-6` - Balanced quality and cost
- `claude-haiku-4-5` - Fast, cost-effective

> **Note:** For newer Claude Opus/Fable/Mythos models that reject custom sampling parameters, `AnthropicClient` automatically omits `temperature` from the API payload.

**Pricing:** See [Anthropic Pricing](https://www.anthropic.com/pricing)

---

### Groq (Fast Inference)

```json
{
  "llm": {
    "provider": "groq",
    "model": "llama-3.3-70b-versatile",
    "temperature": 0.7,
    "max_tokens": 4096
  }
}
```

**Recommended Models:**
- `llama-3.3-70b-versatile` - Capable general-purpose model (default)
- `llama-3.1-8b-instant` - Ultra-low latency
- `openai/gpt-oss-20b` - Open-weight reasoning model

**Pricing:** Free tier available! See [Groq Console](https://console.groq.com/)

---

### Local Ollama (Default)

```json
{
  "llm": {
    "provider": "ollama",
    "base_url": "http://127.0.0.1:11434",
    "model": "qwen3:8b",
    "temperature": 0.7,
    "max_tokens": 2048
  }
}
```

**No API key required** - runs 100% locally.

---

## Programmatic Usage

### Using the Factory Functions

```python
from core.cloud_llm_client import create_llm_client_from_config, get_llm_client

# Get OpenAI client
client = get_llm_client("openai", model="gpt-4o-mini")
response = client.generate("What is the capital of France?")
print(response)

# Get Anthropic client
client = get_llm_client("anthropic", model="claude-sonnet-4-6")
response = client.chat([
    {"role": "user", "content": "Hello, Claude!"}
])
print(response)

# Get Groq client
client = get_llm_client("groq", model="llama-3.3-70b-versatile")
response = client.generate("Explain quantum computing")
print(response)

# Or construct directly from config.json's "llm" section
client = create_llm_client_from_config(config["llm"])
```

### Direct Client Initialization

```python
from core.cloud_llm_client import OpenAIClient, AnthropicClient, GroqClient

# OpenAI
openai_client = OpenAIClient(
    api_key="sk-proj-...",  # Or loaded automatically from .env
    model="gpt-4o-mini",
    temperature=0.7
)

# Anthropic
anthropic_client = AnthropicClient(
    api_key="sk-ant-...",
    model="claude-sonnet-4-6",
    temperature=0.7
)

# Groq
groq_client = GroqClient(
    api_key="gsk_...",
    model="llama-3.3-70b-versatile",
    temperature=0.7
)
```

---

## Advanced Configuration

### Temperature Settings

Controls randomness in responses:

```json
{
 "llm": {
 "temperature": 0.0 // Deterministic (0.0) to Creative (2.0)
 }
}
```

- **0.0-0.3**: Factual, deterministic (good for OSINT, research)
- **0.4-0.7**: Balanced (recommended)
- **0.8-1.0**: Creative (good for brainstorming)

### Token Limits

```json
{
 "llm": {
 "max_tokens": 4096 // Maximum response length
 }
}
```

**Note:** Different models have different context windows (CrawlLama auto-selects context window sizes using longest-prefix matching in `core/model_registry.py`, and pre-flight truncation in `core/prompt_budget.py` keeps the system prompt and trailing user question intact):
- Ollama models: 4K–128K+ tokens (model dependent)
- OpenAI (`gpt-4o` / `gpt-4.1`): 128K–1M tokens
- Anthropic Claude 4.x: 200K tokens
- Groq (`llama-3.3-70b-versatile`): 128K tokens

---

## Testing

Run tests for cloud LLM clients:

```bash
# Run all cloud LLM tests
python -m pytest tests/unit/test_cloud_llm_client.py -v

# Run specific provider tests
python -m pytest tests/unit/test_cloud_llm_client.py::TestOpenAIClient -v
python -m pytest tests/unit/test_cloud_llm_client.py::TestAnthropicClient -v
python -m pytest tests/unit/test_cloud_llm_client.py::TestGroqClient -v
```

---

## Security Best Practices

1. **Never commit `.env` to Git**
 ```bash
 # .gitignore already includes .env
 echo ".env" >> .gitignore
 ```

2. **Use environment variables in production**
 ```bash
 export OPENAI_API_KEY="sk-proj-..."
 export ANTHROPIC_API_KEY="sk-ant-..."
 export GROQ_API_KEY="gsk_..."
 ```

3. **Rotate API keys regularly**
 - OpenAI: https://platform.openai.com/api-keys
 - Anthropic: https://console.anthropic.com/settings/keys
 - Groq: https://console.groq.com/keys

4. **Monitor API usage and costs**
 - Set spending limits in provider dashboards
 - Enable usage alerts

---

## Performance Comparison

| Provider | Typical Latency | Cost | Context Window |
|----------|-----------------|------|----------------|
| **Ollama** | 1–5s (local) | Free | 4K–128K+ (model dependent) |
| **OpenAI** | 1–8s | Pay-per-token | 128K–1M |
| **Anthropic** | 2–8s | Pay-per-token | 200K |
| **Groq** | 0.5–2s | Free tier / pay-per-token | 128K |

**Recommendation:**
- **Development/Testing**: Ollama (`qwen3:8b`, free & private)
- **Production (speed)**: Groq (`llama-3.3-70b-versatile` / `llama-3.1-8b-instant`)
- **Production (quality)**: Anthropic (`claude-sonnet-4-6` / `claude-opus-4-8`)
- **Production (general/coding)**: OpenAI (`gpt-4o-mini` / `gpt-4.1`)

---

## Troubleshooting

### "API key not found" error

```bash
# Check if .env file exists and contains the key
cat .env | grep API_KEY

# Ensure .env is loaded
python -c "from dotenv import load_dotenv; load_dotenv(); import os; print(os.getenv('OPENAI_API_KEY'))"
```

### "Module not found" error

```bash
# Install missing provider extra with uv
uv sync --extra openai --extra anthropic --extra groq
```

### "Invalid API key" error

1. Verify key format:
 - OpenAI: `sk-proj-...`
 - Anthropic: `sk-ant-...`
 - Groq: `gsk_...`

2. Check key validity in provider dashboard

3. Ensure no extra spaces/quotes in `.env`:
 ```bash
 # BAD
 OPENAI_API_KEY="sk-proj-..."

 # GOOD
 OPENAI_API_KEY=sk-proj-...
 ```

### "Rate limit exceeded" error

1. **OpenAI**: Upgrade to paid tier or wait
2. **Anthropic**: Check usage limits in console
3. **Groq**: Free tier has limits, consider paid tier

---

## Additional Resources

- **OpenAI Documentation**: https://platform.openai.com/docs
- **Anthropic Documentation**: https://docs.anthropic.com/
- **Groq Documentation**: https://console.groq.com/docs
- **CrawLlama Main Docs**: [../README.md](../README.md)

---

## Contributing

Found a bug or want to add support for more providers? See [CONTRIBUTING.md](../../CONTRIBUTING.md)

**Potential future providers:**
- Google Gemini API
- Cohere
- Azure OpenAI
- AWS Bedrock
