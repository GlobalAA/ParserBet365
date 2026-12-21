import inspect
import logging
import sys

from loguru import logger

LOG_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
    "<level>{level: <8}</level> | "
    "<level>{message}</level>"
)


class _InterceptHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = inspect.currentframe(), 0
        while frame is not None:
            filename = frame.f_code.co_filename
            is_logging = filename == logging.__file__
            is_frozen = "importlib" in filename and "_bootstrap" in filename
            if depth > 0 and not (is_logging or is_frozen):
                break
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(
            level,
            record.getMessage(),
        )


def configure_logging(level: str = "INFO") -> None:
    normalized_level = level.strip().upper() or "INFO"
    try:
        logger.level(normalized_level)
    except ValueError:
        normalized_level = "INFO"

    logger.remove()
    # diagnose=False запобігає виводу локальних змінних (токенів/паролів) у трейсбеках
    logger.add(
        sys.stderr,
        level=normalized_level,
        format=LOG_FORMAT,
        backtrace=False,
        diagnose=False,
    )
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    for logger_name, std_level in (
        ("sqlalchemy.engine", logging.WARNING),
        ("aiohttp", logging.WARNING),
        ("alembic", logging.INFO),
    ):
        std_logger = logging.getLogger(logger_name)
        std_logger.handlers.clear()
        std_logger.propagate = True
        std_logger.setLevel(std_level)
