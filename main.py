"""CrawlLama - Local AI Search and Answer Agent

A fully local AI system that intelligently answers user queries by combining:
- Ollama (local LLM) for text understanding
- Autonomous web research with structured tool calls
- RAG (Retrieval-Augmented Generation) for context-based answers
"""
from __future__ import annotations

import argparse
import io
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv
from rich.markdown import Markdown
from rich.prompt import Prompt

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))

if TYPE_CHECKING:
    from core.langgraph_agent import MultiHopReasoningAgent

from _version import __version__ as VERSION
from cli.bootstrap import (
    _clean_cache_on_startup,
    _configure_logging,
    _handle_unavailable_ollama,
    _require_config_file,
    _verify_ollama_model_installed,
    clear_configured_cache,
)
from cli.commands import (
    _handle_interactive_command,
    _has_session_conflict,
    _print_interactive_banner,
    _report_unknown_command,
    _show_session_conflict,
)
from cli.config import apply_model_override, load_and_adjust_config, set_session_config
from cli.errors import CrawllamaException
from cli.ollama import stop_ollama_model
from cli.plugin_commands import load_cli_plugins, restart_cli_plugins, shutdown_cli_plugins
from cli.providers import configured_provider
from cli.startup_checks import _initialize_tor_mode_or_exit, startup_check
from cli.ui import console
from core.agent import SearchAgent
from core.agent.constants import has_osint_operators
from core.agent.intents import session_route
from core.agent.session import SessionManager
from core.agent_runtime import release_agents
from utils.cli_input import read_user_input
from utils.patterns import strip_control_chars

# Force UTF-8 encoding for stdout/stderr to handle Unicode characters
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

logger = logging.getLogger("crawllama")

# Confidence above which the adaptive report shows green / yellow
_HIGH_CONFIDENCE = 0.7
_MEDIUM_CONFIDENCE = 0.5
_COMPLEXITY_COLORS = {"low": "green", "mid": "yellow", "high": "red"}


# ---------------------------------------------------------------------------
# Query routing helpers (shared by interactive and direct query mode)
# ---------------------------------------------------------------------------

def _is_osint_query(agent: SearchAgent, query: str) -> bool:
    """Check whether the query uses OSINT operators or has OSINT intent."""
    return has_osint_operators(query) or agent.tools_flow.check_company_osint_intent(query)


def _direct_search_result(answer: str, complexity: str, reasoning: str, *, use_tools: bool = True) -> dict:
    """Build a result dict for queries that bypassed adaptive routing."""
    return {
        "answer": answer,
        "confidence": 1.0,
        "strategy": {
            "complexity": complexity,
            "agent_type": "SearchAgent",
            "use_multihop": False,
            "use_tools": use_tools,
            "max_hops": 0,
            "reasoning": [reasoning]
        },
        "metadata": {
            "complexity_analysis": {},
            "resource_status": {},
            "attempts": 1,
            "escalation_history": [],
            "elapsed_time": 0.0
        }
    }


# ---------------------------------------------------------------------------
# Interactive mode
# ---------------------------------------------------------------------------

def _ensure_osint_terms_accepted(agent: SearchAgent) -> None:
    """Check OSINT terms acceptance on startup and prompt if needed."""
    from core.osint import OSINTCompliance
    compliance = OSINTCompliance(config=agent.config)

    if compliance.check_terms_accepted("default"):
        return

    console.print("\n[bold yellow]=== OSINT Features Available ===[/bold yellow]")
    console.print("[dim]CrawlLama v1.2 includes OSINT features for Email/Phone Intelligence.[/dim]")
    console.print("[dim]Operators: email:, phone:, site:, inurl:, etc.[/dim]\n")

    console.print(compliance.display_terms())

    accept_choice = Prompt.ask(
        "\n[cyan]Would you like to accept the OSINT Terms of Use?[/cyan]",
        choices=["accept", "decline"],
        default="accept"
    )

    if accept_choice.lower() == "accept":
        compliance.accept_terms("default")
        console.print("[green][OK] OSINT Terms accepted. You can now use OSINT features![/green]")
        console.print("[dim]Examples: email:test@example.com, phone:\"+49 151 12345678\", site:github.com[/dim]\n")
    else:
        console.print("[yellow]⚠ OSINT Features will not be activated.[/yellow]")
        console.print("[dim]You can continue to use normal search.[/dim]\n")


def _print_adaptive_report(result: dict) -> None:
    """Print the Adaptive Intelligence Report for a query result."""
    console.print("\n[dim]━━━ Adaptive Intelligence Report ━━━[/dim]")
    strategy = result["strategy"]
    metadata = result["metadata"]

    # Show complexity and agent selection
    complexity_color = _COMPLEXITY_COLORS.get(strategy["complexity"], "white")

    console.print(f"[dim]Complexity:[/dim] [{complexity_color}]{strategy['complexity'].upper()}[/{complexity_color}]")
    console.print(f"[dim]Selected Agent:[/dim] [cyan]{strategy['agent_type']}[/cyan]")
    console.print(f"[dim]Reasoning:[/dim] {strategy['reasoning']}")

    fallback = metadata.get("fallback")
    if fallback == "multihop_empty":
        console.print("[dim]Fallback:[/dim] SearchAgent generated a new answer.")
    elif fallback == "multihop_reused":
        console.print("[dim]Fallback:[/dim] Restored the previous SearchAgent answer.")

    # Show confidence if available
    confidence = result.get("confidence")
    if confidence is not None:
        conf_color = (
            "green" if confidence > _HIGH_CONFIDENCE
            else "yellow" if confidence > _MEDIUM_CONFIDENCE
            else "red"
        )
        console.print(f"[dim]Confidence:[/dim] [{conf_color}]{confidence:.2%}[/{conf_color}]")

    # Show escalation history if any
    if metadata.get("escalation_history"):
        console.print("\n[dim]Escalation History:[/dim]")
        for esc in metadata["escalation_history"]:
            console.print(f"  [dim]Attempt {esc['attempt']}:[/dim] {esc['from_agent']} → {esc['to_agent']}")
            console.print(f"  [dim]Reason:[/dim] {esc['reason']}")

    # Show timing and attempts
    console.print(f"[dim]Attempts:[/dim] {metadata['attempts']}")
    console.print(f"[dim]Processing Time:[/dim] {metadata['elapsed_time']:.2f}s")
    console.print("[dim]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/dim]\n")


def _print_query_failure(e: Exception) -> None:
    """Print an error message for a failed query, with hints for connection issues."""
    error_msg = str(e).lower()
    if "connection" in error_msg or "max retries exceeded" in error_msg or "11434" in error_msg:
        console.print("\n[red][X] LLM Provider is not available[/red]")
        console.print("[yellow]⚠️ Ollama is not running. Please either:[/yellow]")
        console.print("  [cyan]1.[/cyan] Start Ollama: Run 'ollama serve' in another terminal")
        console.print("  [cyan]2.[/cyan] Configure cloud provider: Type '/settings'\n")
    else:
        console.print(f"[red][X] Query processing failed: {e}[/red]")
        console.print("[dim]Please check system logs for details.[/dim]")


# Strategy "complexity" values of queries that bypassed adaptive routing
_BYPASS_COMPLEXITIES = ("osint", "result_reference", "standard")


def _route_query(agent: SearchAgent, adaptive_processor, query: str) -> dict:
    """Run a query through the right pipeline and return an adaptive-style result.

    OSINT queries and result references always use the SearchAgent directly
    (they depend on its session/operators); everything else goes through the
    Adaptive System, or the plain SearchAgent when it is unavailable.
    """
    # Multi-hop has its own search registry, independent of SearchAgent.tools.
    if not agent.enable_web:
        return _direct_search_result(
            agent.query(query, use_tools=False), "standard", "Web search disabled", use_tools=False,
        )

    route = session_route(query)
    if route:
        return _direct_search_result(
            agent.query(query, use_tools=route.use_tools),
            "result_reference" if route == "result_reference" else "standard",
            f"Session request ({route}) - bypassed adaptive routing",
            use_tools=route.use_tools,
        )
    if _is_osint_query(agent, query):
        logger.info("OSINT query detected - using SearchAgent directly")
        return _direct_search_result(
            agent.query(query, use_tools=True), "osint", "OSINT query - bypassed adaptive routing"
        )
    if adaptive_processor is None:
        return _direct_search_result(agent.query(query), "standard", "Adaptive System not available")
    return adaptive_processor.process_query(query=query, force_complexity=None, enable_escalation=True)


def _process_interactive_query(agent: SearchAgent, adaptive_processor, query: str) -> None:
    """Process a normal (non-command) query with the Adaptive System."""

    if agent.enable_web:
        console.print("\n[dim][Search] Analyzing query complexity...[/dim]\n")

    try:
        result = _route_query(agent, adaptive_processor, query)

        # Display response with metadata. Answers quote web/OSINT content:
        # strip terminal escapes before Rich prints them raw.
        console.print(Markdown(strip_control_chars(result["answer"])))

        if _has_session_conflict(agent):
            _show_session_conflict()

        # Show adaptive metadata (if enabled in config)
        if agent.enable_web and agent.config.get("ui", {}).get("show_adaptive_report", True):
            _print_adaptive_report(result)

    except Exception as e:
        _print_query_failure(e)


def interactive_mode(agent: SearchAgent, adaptive_processor=None, multihop_agent=None):
    """
    Run agent in interactive mode with Adaptive Agent Selection.

    Args:
        agent: Initialized SearchAgent instance
        adaptive_processor: AdaptiveQueryProcessor for intelligent agent selection (required with web enabled)
        multihop_agent: MultiHopReasoningAgent for complex queries
    """
    if agent.enable_web and not adaptive_processor:
        console.print("[red][X] ERROR: Adaptive System is not available![/red]")
        console.print("[yellow]The Adaptive System is required. Please check initialization.[/yellow]")
        return

    if agent.enable_web:
        _ensure_osint_terms_accepted(agent)
    _print_interactive_banner(enable_web=agent.enable_web)

    while True:
        try:
            # Get user input
            query = read_user_input()

            if not query.strip():
                continue

            # Built-in commands are slash-only: "settings" is treated as a normal
            # query, while "/settings" runs the command. Everything after the
            # leading slash is dispatched to the command handler; if it is not a
            # known single-word command it gets a hint; longer text is a normal query.
            query = query.strip()
            if query.startswith("/"):
                query = query[1:].lstrip()

                action = _handle_interactive_command(agent, query)
                if action == "exit":
                    break
                if action == "restart":
                    return "RESTART"  # Signal to restart agent
                if action == "handled":
                    continue
                if _report_unknown_command(query):
                    continue

            _process_interactive_query(agent, adaptive_processor, query)

        except KeyboardInterrupt:
            console.print("\n[yellow]Interrupted. Use '/exit' to quit.[/yellow]")
            continue
        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")


# ---------------------------------------------------------------------------
# Direct query mode
# ---------------------------------------------------------------------------

def direct_query_mode(agent: SearchAgent, query: str, adaptive_processor=None):
    """
    Process single query and exit.

    Args:
        agent: Initialized SearchAgent instance
        query: Query string
        adaptive_processor: AdaptiveQueryProcessor for intelligent agent selection (optional, fallback to standard agent)
    """
    try:
        console.print(f"[cyan]Query:[/cyan] {query}\n")

        result = _route_query(agent, adaptive_processor, query)
        console.print(Markdown(strip_control_chars(result["answer"])))

        # Show brief metadata for adaptive answers (if enabled in config)
        adaptive = result["strategy"]["complexity"] not in _BYPASS_COMPLEXITIES
        if adaptive and agent.config.get("ui", {}).get("show_adaptive_report", True):
            console.print(f"\n[dim]Complexity: {result['strategy']['complexity'].upper()} | "
                         f"Agent: {result['strategy']['agent_type']} | "
                         f"Time: {result['metadata']['elapsed_time']:.2f}s[/dim]")

    except Exception as e:
        raise CrawllamaException(f"Query processing failed: {e}", 1) from e


# ---------------------------------------------------------------------------
# Main entry point helpers
# ---------------------------------------------------------------------------

def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="CrawlLama - Local Search and Answer Agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                                    # Interactive mode
  %(prog)s "What is Python?"                  # Direct question
  %(prog)s --no-web "Explain photosynthesis"  # No web search
  %(prog)s --model qwen3:8b "Question"        # Different model
        """
    )

    parser.add_argument(
        "query",
        nargs="*",
        help="Direct question (optional, starts interactive mode if empty)"
    )

    parser.add_argument(
        "--config",
        default="config.json",
        help="Path to configuration file (default: config.json)"
    )

    parser.add_argument(
        "--no-web",
        action="store_true",
        help="Disable web search and multi-hop routing (uses the configured model)"
    )

    parser.add_argument(
        "--model",
        help="Override LLM model (e.g. qwen3:8b, gpt-4o-mini)"
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug mode"
    )

    parser.add_argument(
        "--stats",
        action="store_true",
        help="Show agent statistics and exit"
    )

    parser.add_argument(
        "--clear-cache",
        action="store_true",
        help="Clear cache and exit"
    )

    parser.add_argument(
        "--stop",
        action="store_true",
        help="Unload the configured Ollama model from RAM/VRAM and exit"
    )

    parser.add_argument(
        "--setup-keys",
        action="store_true",
        help="Interactive setup for API keys"
    )

    return parser


def _new_search_agent(config: dict, args: argparse.Namespace, *, defer_activation: bool = False) -> SearchAgent:
    """Construct a SearchAgent from the config and the command-line flags."""
    return SearchAgent(
        config=config, enable_web=not args.no_web, debug=args.debug, defer_activation=defer_activation,
    )


def _create_search_agent(config: dict, args: argparse.Namespace) -> SearchAgent:
    """Initialize the standard SearchAgent."""
    try:
        agent = _new_search_agent(config, args)
        console.print("[green][OK] SearchAgent initialized[/green]")
        return agent
    except Exception as e:
        raise CrawllamaException(f"Failed to initialize agent: {e}", 1) from e


def _create_multihop_agent(config: dict) -> MultiHopReasoningAgent | None:
    """Initialize the multi-hop agent (optional, for adaptive mode)."""
    try:
        from core.langgraph_agent import create_multihop_agent

        multihop_agent = create_multihop_agent(config)
        console.print("[green][OK] MultiHopAgent initialized[/green]")
        return multihop_agent
    except Exception as e:
        console.print(f"[yellow]⚠ MultiHopAgent not available: {e}[/yellow]")
        console.print("[dim]Adaptive mode will be limited[/dim]")
        return None


def _build_adaptive_processor(config: dict, agent: SearchAgent, multihop_agent):
    """Build the adaptive query processor (shared by create/restart paths).

    System monitoring is optional and degrades quietly. Raises on hard
    failure; callers decide how to surface it.
    """
    from core.bootstrap import build_adaptive_system, get_health_monitoring

    system_monitor = None
    performance_tracker = None
    try:
        system_monitor, performance_tracker = get_health_monitoring()
    except Exception:
        console.print("[yellow]⚠ System monitoring unavailable (optional)[/yellow]")

    _adaptive_manager, adaptive_processor = build_adaptive_system(
        config, agent, multihop_agent, system_monitor, performance_tracker
    )
    return adaptive_processor


def _create_adaptive_processor(config: dict, agent: SearchAgent,
                               multihop_agent: MultiHopReasoningAgent | None):
    """Initialize the Adaptive System (REQUIRED for v1.4.4+)."""
    if not multihop_agent:
        raise CrawllamaException(
            "MultiHopAgent initialization failed. Adaptive System requires both SearchAgent and MultiHopAgent.",
            1
        )

    try:
        adaptive_processor = _build_adaptive_processor(config, agent, multihop_agent)
        console.print("[green][OK] Adaptive Hopping System initialized[/green]")
        console.print("[bold green][AI] Adaptive Intelligence: ACTIVE[/bold green]")
        console.print("[dim]All queries will be automatically analyzed for optimal agent selection[/dim]\n")
        return adaptive_processor
    except Exception as e:
        raise CrawllamaException(
            f"Adaptive System initialization failed: {e}\nThis feature is required in v{VERSION}.",
            1
        ) from e


def _restart_adaptive_processor(config: dict, agent: SearchAgent, multihop_agent):
    """Re-create the adaptive processor after a restart. Returns None if unavailable."""
    if not multihop_agent:
        return None
    try:
        adaptive_processor = _build_adaptive_processor(config, agent, multihop_agent)
        console.print("[green][OK] Adaptive System restarted[/green]")
        return adaptive_processor
    except Exception as e:
        console.print(f"[yellow]⚠ Adaptive System not available: {e}[/yellow]")
        return None


def _initialize_routing(config: dict, agent: SearchAgent, *, restart: bool = False) -> tuple:
    """Build web routing for startup or restart, preserving their failure policies."""
    if not agent.enable_web:
        return None, None
    multihop_agent = _create_multihop_agent(config)
    initialize = _restart_adaptive_processor if restart else _create_adaptive_processor
    try:
        return multihop_agent, initialize(config, agent, multihop_agent)
    except BaseException:
        release_agents(None, multihop_agent)
        raise


def _load_runtime_config(args: argparse.Namespace) -> dict:
    """Load config.json with provider-based adjustments and the --model override.

    Shared by startup and the /settings restart, so a provider switch gets the
    same token/context adjustments after a restart as on a fresh start.
    """
    config = load_and_adjust_config(args.config)
    apply_model_override(config)
    return config


def _reinitialize_agents(
    config: dict, args: argparse.Namespace, require_adaptive: bool = False,
    *, previous_session: SessionManager | None = None,
) -> tuple:
    """
    Re-create all agents after a settings change.

    Raises if the SearchAgent fails, or - when ``require_adaptive`` is set
    because the adaptive system was running before - if it cannot be
    rebuilt; interactive mode cannot run without it, so the caller then
    keeps the old agents instead of exiting.
    """
    agent = _new_search_agent(config, args, defer_activation=True)
    multihop_agent = adaptive_processor = None
    try:
        multihop_agent, adaptive_processor = _initialize_routing(config, agent, restart=True)
        if require_adaptive and agent.enable_web and adaptive_processor is None:
            raise RuntimeError("Adaptive System could not be restarted")
        if isinstance(previous_session, SessionManager):
            agent.session.inherit_export_text(previous_session)
        agent.activate_runtime()
    except BaseException:
        release_agents(agent, multihop_agent, adaptive_processor)
        raise
    return agent, multihop_agent, adaptive_processor


def _run_interactive_with_restart(args: argparse.Namespace, agent: SearchAgent,
                                  multihop_agent, adaptive_processor) -> None:
    """Own the active clients until exit and retire each replaced group once."""
    try:
        while True:
            # Interactive edits replace whole sections on the shared dictionary.
            running_config = agent.config.copy()
            if interactive_mode(agent, adaptive_processor, multihop_agent) != "RESTART":
                return

            try:
                console.print("[cyan]Reloading configuration...[/cyan]")
                config = _load_runtime_config(args)
                console.print("[cyan]Reinitializing agents...[/cyan]")
                replacement = _reinitialize_agents(
                    config, args, require_adaptive=adaptive_processor is not None,
                    previous_session=agent.session,
                )
            except Exception as exc:
                # The settings command may already have published a new config.
                # The clients still use the old one until a restart succeeds.
                agent.config.clear()
                agent.config.update(running_config)
                console.print(f"[red]Error restarting ({type(exc).__name__})[/red]")
                console.print("[yellow]Continuing with old agents. Saved settings remain on disk.[/yellow]\n")
                continue

            release_agents(agent, multihop_agent, adaptive_processor, replacement=replacement)
            agent, multihop_agent, adaptive_processor = replacement
            try:
                restart_cli_plugins()
            except Exception as exc:
                console.print(f"[yellow]Agents restarted, but plugin reload failed ({type(exc).__name__})[/yellow]")
            else:
                console.print("[green][OK] All agents successfully restarted![/green]\n")
    finally:
        release_agents(agent, multihop_agent, adaptive_processor)


def _run_startup_checks(config: dict, config_path: str) -> None:
    """Run the startup checks and resolve an unreachable or model-less Ollama."""
    startup_results = startup_check(config)

    # Check for critical failures (directories)
    if startup_results.get("directories", {}).get("status") is False:
        raise CrawllamaException("Critical: Directory initialization failed", 1)

    # Show warning if Ollama is not available and ask user what to do
    ollama_unavailable = startup_results.get("ollama", {}).get("status") is False
    if ollama_unavailable:
        ollama_unavailable = not _handle_unavailable_ollama(config, config_path)

    if configured_provider(config) == "ollama" and not ollama_unavailable:
        _verify_ollama_model_installed(config, config_path, startup_results.get("ollama", {}).get("models"))


def main():
    """Main entry point."""
    args = _build_arg_parser().parse_args()

    # Handle API key setup
    if args.setup_keys:
        from utils.secure_config import SecureConfig
        config_manager = SecureConfig()
        config_manager.setup_interactive()
        return

    # Load environment variables
    load_dotenv()

    # Check for config.json existence before loading
    _require_config_file(args.config)
    set_session_config(args.config, args.model)
    config = _load_runtime_config(args)

    _configure_logging(config, args.debug)

    # Only talks to the local Ollama server, so it needs neither Tor nor agents.
    if args.stop:
        stop_ollama_model(config)
        return

    # Clearing the local cache does not require network access.
    if args.clear_cache:
        clear_configured_cache(config)
        return

    # Verify Tor before startup checks or agents can make web requests.
    _initialize_tor_mode_or_exit(config)
    _run_startup_checks(config, args.config)
    _clean_cache_on_startup(config)

    agent = _create_search_agent(config, args)
    multihop_agent = adaptive_processor = None
    interactive_owns_agents = False
    try:
        if args.stats:
            stats = agent.get_stats()
            console.print("\n[bold]Agent Statistics:[/bold]")
            console.print(json.dumps(stats, indent=2, ensure_ascii=False))
            return

        multihop_agent, adaptive_processor = _initialize_routing(config, agent)
        try:
            load_cli_plugins(args.config)
            if args.query:
                direct_query_mode(agent, " ".join(args.query), adaptive_processor)
            else:
                interactive_owns_agents = True
                _run_interactive_with_restart(args, agent, multihop_agent, adaptive_processor)
        finally:
            shutdown_cli_plugins()
    finally:
        if not interactive_owns_agents:
            release_agents(agent, multihop_agent, adaptive_processor)
        if agent.enable_web and not args.stats:
            from core.health import shutdown_monitoring

            try:
                shutdown_monitoring()
            except Exception as exc:
                logger.warning("Monitoring shutdown failed (%s)", type(exc).__name__)


if __name__ == "__main__":
    try:
        main()
    except CrawllamaException as e:
        console.print(f"[red]Error: {e.message}[/red]")
        sys.exit(e.exit_code)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted by user[/yellow]")
        sys.exit(0)
    except Exception as e:
        console.print(f"[red]Unexpected error: {e}[/red]")
        sys.exit(1)
