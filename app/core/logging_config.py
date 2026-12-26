from logging.config import dictConfig
from pathlib import Path


def setup_logging() -> None:
    Path("logs").mkdir(exist_ok=True)
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "brief": {
                    "format": "%(asctime)s - %(levelname)-8s - %(message)s",
                    "datefmt": "%H:%M:%S",
                },
                "precise": {
                    "format": "%(asctime)s - %(levelname)s - %(name)s - %(filename)s:%(funcName)s:%(lineno)d - %(message)s",
                },
            },
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "formatter": "brief",
                    "level": "INFO",
                },
                "file": {
                    "class": "logging.handlers.TimedRotatingFileHandler",
                    "filename": "logs/app.log",
                    "formatter": "precise",
                    "level": "DEBUG",
                    "when": "midnight",
                    "backupCount": 30,
                    "encoding": "utf-8",
                },
            },
            "loggers": {
                "app": {
                    "level": "DEBUG",
                    "handlers": ["console", "file"],
                    "propagate": False,
                },
                "__main__": {
                    "level": "DEBUG",
                    "handlers": ["console", "file"],
                    "propagate": False,
                },
            },
            "root": {
                "level": "WARNING",
                "handlers": ["console", "file"],
            },
        }
    )
