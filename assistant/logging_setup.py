"""Local rotating diagnostic logging; do not log private content."""

import logging
from logging.handlers import TimedRotatingFileHandler

from assistant.config import Config


def configure_logging(config: Config) -> logging.Logger:
    """Configure one local logger with daily rotation."""
    logger = logging.getLogger("clem")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        config.paths.logs.mkdir(parents=True, exist_ok=True)
        handler = TimedRotatingFileHandler(
            config.paths.logs / "clem.log",
            when="midnight",
            backupCount=config.security.log_retention_days,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    return logger
