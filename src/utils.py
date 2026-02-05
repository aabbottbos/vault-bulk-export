"""
Utility functions for the Veeva Vault bulk export system.
Includes logging setup, retry logic, resume state management, and file sanitization.
"""

import json
import logging
import re
import time
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional


def setup_logging(log_level: str = "INFO", log_file: Optional[str] = None) -> logging.Logger:
    """
    Configure application logging with console and optional file output.

    Args:
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR)
        log_file: Optional path to log file

    Returns:
        Configured logger instance
    """
    # Create logger
    logger = logging.getLogger("vault_export")
    logger.setLevel(getattr(logging, log_level.upper()))

    # Remove existing handlers to avoid duplicates
    logger.handlers.clear()

    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(getattr(logging, log_level.upper()))
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    # File handler (if specified)
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file)
        file_handler.setLevel(getattr(logging, log_level.upper()))
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


def retry_with_backoff(
    max_attempts: int = 3,
    backoff_seconds: float = 5.0,
    exceptions: tuple = (Exception,)
):
    """
    Decorator to retry a function with exponential backoff.

    Args:
        max_attempts: Maximum number of retry attempts
        backoff_seconds: Initial backoff time (doubles each retry)
        exceptions: Tuple of exception types to catch and retry

    Returns:
        Decorated function
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            logger = logging.getLogger("vault_export")
            attempt = 1
            current_backoff = backoff_seconds

            while attempt <= max_attempts:
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    if attempt == max_attempts:
                        logger.error(f"{func.__name__} failed after {max_attempts} attempts: {e}")
                        raise

                    logger.warning(
                        f"{func.__name__} failed (attempt {attempt}/{max_attempts}): {e}. "
                        f"Retrying in {current_backoff}s..."
                    )
                    time.sleep(current_backoff)
                    current_backoff *= 2  # Exponential backoff
                    attempt += 1

        return wrapper
    return decorator


class ResumeStateManager:
    """
    Manages resume state for interrupted export runs.
    Tracks completed jobs and downloaded documents.
    """

    def __init__(self, state_file: str):
        """
        Initialize resume state manager.

        Args:
            state_file: Path to JSON state file
        """
        self.state_file = Path(state_file)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.logger = logging.getLogger("vault_export")

    def load(self) -> dict[str, Any]:
        """
        Load resume state from file.

        Returns:
            Resume state dictionary or empty dict if file doesn't exist
        """
        if not self.state_file.exists():
            self.logger.info("No resume state found - starting fresh")
            return {
                "completed_jobs": [],
                "downloaded_document_ids": [],
                "last_updated": None
            }

        try:
            with open(self.state_file, 'r') as f:
                state = json.load(f)
                self.logger.info(
                    f"Loaded resume state: {len(state.get('completed_jobs', []))} jobs, "
                    f"{len(state.get('downloaded_document_ids', []))} documents downloaded"
                )
                return state
        except Exception as e:
            self.logger.error(f"Failed to load resume state: {e}")
            return {
                "completed_jobs": [],
                "downloaded_document_ids": [],
                "last_updated": None
            }

    def save(self, state: dict[str, Any]):
        """
        Save resume state to file.

        Args:
            state: State dictionary to save
        """
        try:
            state["last_updated"] = datetime.now().isoformat()
            with open(self.state_file, 'w') as f:
                json.dump(state, f, indent=2)
            self.logger.debug(f"Resume state saved to {self.state_file}")
        except Exception as e:
            self.logger.error(f"Failed to save resume state: {e}")

    def add_completed_job(self, job_id: str, state: dict[str, Any]) -> dict[str, Any]:
        """
        Add a completed job to the resume state.

        Args:
            job_id: Job ID to add
            state: Current state dictionary

        Returns:
            Updated state dictionary
        """
        if job_id not in state.get("completed_jobs", []):
            state.setdefault("completed_jobs", []).append(job_id)
            self.save(state)
        return state

    def add_downloaded_document(self, doc_id: str, state: dict[str, Any]) -> dict[str, Any]:
        """
        Add a downloaded document to the resume state.

        Args:
            doc_id: Document ID to add
            state: Current state dictionary

        Returns:
            Updated state dictionary
        """
        if doc_id not in state.get("downloaded_document_ids", []):
            state.setdefault("downloaded_document_ids", []).append(doc_id)
            self.save(state)
        return state

    def clear(self):
        """Clear resume state (for fresh runs)."""
        if self.state_file.exists():
            self.state_file.unlink()
            self.logger.info("Resume state cleared")


def sanitize_filename(text: str) -> str:
    """
    Sanitize text for use in filenames.
    Removes or replaces invalid characters.

    Args:
        text: Text to sanitize

    Returns:
        Sanitized text safe for filenames
    """
    if not text:
        return "UNKNOWN"

    # Replace invalid filename characters with underscores
    # Invalid: / \ : * ? " < > |
    sanitized = re.sub(r'[/\\:*?"<>|]', '_', text)

    # Remove leading/trailing whitespace and dots
    sanitized = sanitized.strip('. ')

    # Replace multiple consecutive underscores/spaces with single underscore
    sanitized = re.sub(r'[_\s]+', '_', sanitized)

    # Limit length to avoid filesystem issues (max 200 chars for filename component)
    if len(sanitized) > 200:
        sanitized = sanitized[:200]

    return sanitized if sanitized else "UNKNOWN"


def format_file_size(size_bytes: int) -> str:
    """
    Format file size in human-readable format.

    Args:
        size_bytes: Size in bytes

    Returns:
        Formatted size string (e.g., "1.5 MB")
    """
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} PB"


def mask_sensitive_data(text: str, patterns: list[str] = None) -> str:
    """
    Mask sensitive data in text (for logging).

    Args:
        text: Text to mask
        patterns: List of regex patterns to mask (default: passwords)

    Returns:
        Text with sensitive data masked
    """
    if patterns is None:
        patterns = [
            r'(password["\s:=]+)([^&\s"]+)',  # password=xxx or password: xxx
            r'(sessionId["\s:=]+)([^&\s"]+)',  # sessionId=xxx
        ]

    masked = text
    for pattern in patterns:
        masked = re.sub(pattern, r'\1****', masked, flags=re.IGNORECASE)

    return masked
