from __future__ import annotations

import logging
import os
import sys
from pathlib import Path


def _default_log_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base_dir = Path(local_app_data) / "SnapScale"
    else:
        base_dir = Path.home() / ".snapscale"
    try:
        base_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return Path("snapscale.log")
    return base_dir / "snapscale.log"


def setup_logging(log_file: str | Path | None = None) -> logging.Logger:
    logger = logging.getLogger("SnapScale")
    logger.setLevel(logging.INFO)

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    target_file = Path(log_file) if log_file is not None else _default_log_path()
    try:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except Exception as exc:
        logger.warning(f"Failed to set up file logging: {exc}")

    return logger


logger = setup_logging()
