# Cloud LLM Provider Selection in CLI Settings

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

Switch between Ollama and the cloud providers from the interactive CLI. SDK installation, API keys, model overview and Python usage are described in [CLOUD_LLM_INTEGRATION.md](CLOUD_LLM_INTEGRATION.md).

## Switch the Provider

1. Install the provider's extra and set its API key in `.env` (not needed for Ollama).
2. Start interactive mode with `./run.sh` and enter `/settings`.
3. Confirm that you want to change the settings and choose the category `llm`.
4. Answer the prompts:

   ```text
   LLM Provider [ollama/openai/anthropic/groq] (ollama): groq
   LLM Model (llama-3.3-70b-versatile):
   Temperature (0.0-1.0) (0.7):
   Max Tokens / Context Size (1000-32000) (16000): 4096
   ```

5. Confirm "Save settings?" and "Restart agent to apply changes?".

After a provider change, the CLI proposes the default model of the new provider. Namespaced names such as `openai/gpt-oss-20b` are accepted. For Ollama it also lists the installed models.

To change only the model, use `/model <name>`. It saves the choice and restarts the agent. With Ollama, `/model` without a name lists the installed models, and models that are not installed are refused.

## Prompts in Detail

- **Temperature:** 0.0–0.3 for factual answers (OSINT, research), 0.4–0.7 balanced, 0.8–1.0 creative. Claude models that reject this parameter do not receive it.
- **Max Tokens / Context Size:** This sets `llm.max_tokens`, the maximum length of an answer. The context window is a separate setting, `llm.context_window`. The CLI recommends 10k–16k for an RTX 3080 or better, 6k–8k for an RTX 3060/3070 and 2k–4k on a CPU.
- **Automatic limits:** If `max_tokens` still has the default of the other provider type, CrawlLama adjusts it together with the context limits. See [Automatic token limits](CONFIG_REFERENCE.md#automatic-token-limits).

## Saving and Restarting

- Declining the save prompt discards your edits. If saving fails, the session keeps its settings and the CLI skips the restart.
- If the new agents cannot start after a successful save, the running clients keep their previous configuration. The new settings remain on disk: correct them and run `/restart`.
- If you ask `/restart` to save the session and that fails, the restart is cancelled and the conversation stays open.
- Edits are applied to the latest contents of the file selected with `--config`.
- A model set with `--model` is temporary and is not written when you save unrelated settings. Saving a different model through `/model` or `/settings` ends the override.

## Troubleshooting

| Problem | Solution |
|---------|----------|
| API key not found or invalid | See [Cloud LLM troubleshooting](CLOUD_LLM_INTEGRATION.md#troubleshooting) |
| Agent does not restart after switching | Install the SDK: `uv sync --extra openai` (or `anthropic`, `groq`). Name every extra you use in the same command |
| Provider change has no effect | Run `/restart` |
