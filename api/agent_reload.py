"""Change settings and restart the agents inside the running API process.

The web counterpart of the CLI's ``/settings``, ``/model`` and ``/restart``.
Everything here blocks and must hold the agent lock
(``runtime.run_agent_operation``), so no chat is answered by a half-replaced
agent.
"""
from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

from api import app_config, runtime
from api.app_config import config, config_lock
from cli.config import adjust_config_for_provider
from cli.providers import configured_provider
from core.agent import SearchAgent
from core.agent_runtime import release_agents
from core.bootstrap import build_adaptive_system
from core.langgraph_agent import create_multihop_agent
from utils.config_file import (
    ConfigConflict,
    locked_config,
    merge_setting,
    read_config,
    read_config_snapshot,
    same_setting,
    stage_config,
    validate_setting,
)
from utils.private_files import private_file_writer

logger = logging.getLogger("crawllama")

CONFIG_PATH = "config.json"


class RestartFailed(RuntimeError):
    """The new agents could not be built; the old ones keep running."""


class SettingsRollbackFailed(RuntimeError):
    """The failed settings change could not be undone on disk."""


def _replace_live_config(new: dict[str, Any]) -> None:
    """Agents, routers and tools share this dict: keep the object, swap the content."""
    with config_lock:
        # No clear(): routes that read without the lock must never see an empty config.
        for key in config.keys() - new.keys():
            del config[key]
        config.update(new)


def _build_agents() -> tuple:
    agent = SearchAgent(config=config, enable_web=True, debug=False, defer_activation=True)
    multihop = processor = None
    try:
        multihop = create_multihop_agent(config)
        manager, processor = build_adaptive_system(config, agent, multihop, runtime.system_monitor)
        agent.activate_runtime()
    except BaseException:
        release_agents(agent, multihop, processor)
        raise
    return agent, multihop, manager, processor


def restart_agents() -> None:
    """Re-read config.json and replace all agents, or keep the old ones on failure."""
    previous = deepcopy(config)
    try:
        _replace_live_config(read_config(CONFIG_PATH))
        agent, multihop, manager, processor = _build_agents()
    except Exception as exc:
        _replace_live_config(previous)
        logger.error("Agent restart failed (%s)", type(exc).__name__)
        raise RestartFailed from exc

    retired = runtime.agent, runtime.multihop_agent, runtime.adaptive_query_processor
    runtime.agent, runtime.multihop_agent = agent, multihop
    runtime.adaptive_manager, runtime.adaptive_query_processor = manager, processor
    app_config.CONFIG_LOADED_FROM_FILE = True
    release_agents(*retired, replacement=(agent, multihop, processor))
    logger.info("Agents restarted")


def _write_settings(changes: dict[str, dict[str, Any]]) -> tuple[dict, dict]:
    """Merge *changes* into config.json. Returns the file content before and after."""
    with locked_config(CONFIG_PATH) as path:
        try:
            before, revision = read_config_snapshot(path)
        except (OSError, ValueError) as exc:
            raise ConfigConflict("Cannot read configuration") from exc
        if "llm" in changes and configured_provider(before) != configured_provider(config):
            raise ConfigConflict("Provider changed on disk")
        after = deepcopy(before)
        for category, values in changes.items():
            section = after.setdefault(category, {})
            if not isinstance(section, dict):
                raise ConfigConflict("Configuration section changed type")
            for key, value in values.items():
                validate_setting(category, key, value)
                # Like the CLI, a setting missing from an older file is created.
                merge_setting(section, config.get(category, {}), key, value, allow_create=True)
        if "provider" in changes.get("llm", {}):
            # Local and cloud models get different token limits, as in the CLI.
            adjust_config_for_provider(after)
        with private_file_writer(path) as stream:
            stage_config(stream, after, path, revision)
    return before, after


def _restore_file(before: dict, after: dict) -> None:
    """Undo our own write, unless somebody else has edited the file since."""
    with locked_config(CONFIG_PATH) as path:
        current, revision = read_config_snapshot(path)
        if not same_setting(current, after):
            raise ConfigConflict("Configuration changed after the settings were written")
        with private_file_writer(path) as stream:
            stage_config(stream, before, path, revision)


def apply_settings(changes: dict[str, dict[str, Any]], *, restart: bool) -> None:
    """Save validated settings and activate them.

    When the agents cannot start with them (a cloud provider without its API
    key, for example), the file is rolled back as well. Otherwise the next
    start of the program would fail with a setting that never worked.
    """
    before, after = _write_settings(changes)
    if restart:
        try:
            restart_agents()
        except RestartFailed:
            try:
                _restore_file(before, after)
            except ConfigConflict:
                raise
            except (OSError, ValueError) as exc:
                logger.error("Could not roll back the configuration (%s)", type(exc).__name__)
                raise SettingsRollbackFailed from exc
            raise
        return
    with config_lock:
        for category, values in changes.items():
            config.setdefault(category, {}).update(deepcopy(values))
