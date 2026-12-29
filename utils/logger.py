"""Structured logging module for CrawlLama."""
import json
import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from utils.datetime_utils import utcnow
from utils.private_files import chmod_quietly, create_owner_only
from utils.units import BYTES_PER_MB

# Rotation: size of one log file and number of rotated files kept
_LOG_MAX_BYTES = 10 * BYTES_PER_MB
_LOG_BACKUP_COUNT = 5


class SecureRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that keeps every (re)opened log file owner-only (0o600).

    Logs may contain queries, OSINT targets and IPs. The base handler applies
    only the process umask to each file it opens (initially and after every
    rollover), which typically yields 0o644 and lets every local user read it.
    """

    def _open(self):
        # Create the file owner-only BEFORE the base class opens it: opening
        # first and chmod-ing afterwards left a window in which another local
        # user could open the umask-permission file and keep reading it.
        create_owner_only(self.baseFilename)
        stream = super()._open()
        # An existing file (created by an older version) is tightened too
        chmod_quietly(self.baseFilename)
        return stream


class JSONFormatter(logging.Formatter):
    """Custom JSON formatter for structured logs."""

    def format(self, record: logging.LogRecord) -> str:
        """Format log record as JSON."""
        log_data: dict[str, Any] = {
            "timestamp": utcnow().isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno
        }

        # Add exception info if present
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)

        # Add extra fields
        if hasattr(record, "extra_data"):
            log_data.update(record.extra_data)

        return json.dumps(log_data)


class Logger:
    """Unified logger manager for CrawlLama."""
    
    _initialized_loggers = set()
    # (resolved log file, format) -> (file handler, console handler), shared by all loggers
    _handlers_by_file: dict = {}
    _handlers_lock = threading.Lock()
    _default_config = {
        "log_file": "logs/app.log",
        "level": "INFO",
        "format_type": "json"
    }
    
    @classmethod
    def configure(cls, log_file: str = "logs/app.log", level: str = "INFO", format_type: str = "json"):
        """
        Configure default logger settings.
        
        Args:
            log_file: Path to log file
            level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)
            format_type: Format type ("json" or "text")
        """
        cls._default_config = {
            "log_file": log_file,
            "level": level,
            "format_type": format_type
        }
    
    @classmethod
    def get(cls, name: str | None = None) -> logging.Logger:
        """
        Get or create logger instance with consistent configuration.
        
        Args:
            name: Logger name (default: "crawllama", or use __name__ for module-specific)
            
        Returns:
            Configured logger instance
            
        Examples:
            >>> logger = Logger.get()  # Default "crawllama" logger
            >>> logger = Logger.get(__name__)  # Module-specific logger
        """
        # Use default name if not specified
        if name is None:
            name = "crawllama"
        
        # Get logger instance
        logger = logging.getLogger(name)
        
        # Initialize if not already done
        if name not in cls._initialized_loggers:
            cls._initialize_logger(logger)
            cls._initialized_loggers.add(name)
        
        return logger
    
    @classmethod
    def _initialize_logger(cls, logger: logging.Logger):
        """Initialize logger with handlers and formatters."""
        config = cls._default_config
        
        # Set level
        logger.setLevel(getattr(logging, config["level"].upper()))
        
        # Prevent duplicate handlers
        if logger.handlers:
            return
        
        file_handler, console_handler = cls._shared_handlers(config)
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    @classmethod
    def _shared_handlers(cls, config: dict) -> tuple[logging.Handler, logging.Handler]:
        """The one file handler and console handler for a log file.

        Every module logger must write through the same RotatingFileHandler:
        with one handler per logger on the same file, the first rotation
        leaves all the others holding the renamed file, each of them rotates
        again on its next write, and the backups end up as tiny fragments.
        """
        key = (str(Path(config["log_file"]).resolve()), config["format_type"])
        with cls._handlers_lock:
            handlers = cls._handlers_by_file.get(key)
            if handlers is not None:
                return handlers

            # Create logs directory
            log_path = Path(config["log_file"])
            log_path.parent.mkdir(parents=True, exist_ok=True)

            # File handler with log rotation (owner-only, see SecureRotatingFileHandler)
            file_handler = SecureRotatingFileHandler(
                config["log_file"],
                maxBytes=_LOG_MAX_BYTES,
                backupCount=_LOG_BACKUP_COUNT,
                encoding="utf-8"
            )
            if config["format_type"] == "json":
                file_handler.setFormatter(JSONFormatter())
            else:
                file_handler.setFormatter(
                    logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
                )

            # Console handler with simple format
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(
                logging.Formatter('%(levelname)s: %(message)s')
            )
            handlers = (file_handler, console_handler)
            cls._handlers_by_file[key] = handlers
            return handlers
