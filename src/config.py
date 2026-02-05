"""
Configuration management for Veeva Vault bulk export.
Loads settings from YAML config file and environment variables.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml
from dotenv import load_dotenv


@dataclass
class ExportConfig:
    """Export parameters configuration."""
    source: bool = True
    renditions: bool = False
    text: bool = False
    document_status: str = "Steady"


@dataclass
class OutputConfig:
    """Output settings configuration."""
    directory: str = "./output"
    manifest_file: str = "./output/manifest.csv"
    error_log: str = "./logs/errors.log"
    resume_state_file: str = "./logs/.resume_state.json"


@dataclass
class OperationConfig:
    """Operational parameters configuration."""
    batch_size: int = 10000
    polling_interval_seconds: int = 10
    download_threads: int = 10
    log_level: str = "INFO"
    retry_attempts: int = 3
    retry_backoff_seconds: float = 5.0


@dataclass
class VaultConfig:
    """
    Complete configuration for Veeva Vault bulk export.
    """
    # Environment variables (credentials)
    vault_url: str
    username: str
    password: str
    api_version: str = "v24.1"

    # YAML configuration
    studies: list[str] = field(default_factory=list)
    metadata_fields: list[str] = field(default_factory=list)
    file_naming_pattern: str = "{type__v}_{subtype__v}_{classification__v}"
    export: ExportConfig = field(default_factory=ExportConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    operation: OperationConfig = field(default_factory=OperationConfig)

    @property
    def base_url(self) -> str:
        """Get base API URL."""
        return f"{self.vault_url}/api/{self.api_version}"

    def get_export_params(self) -> dict[str, str]:
        """
        Get export parameters as query string dict.

        Returns:
            Dictionary of export parameters for API request
        """
        return {
            "source": str(self.export.source).lower(),
            "renditions": str(self.export.renditions).lower(),
            "text": str(self.export.text).lower(),
        }

    def get_required_fields(self) -> list[str]:
        """
        Get list of all required VQL fields.
        Always includes id, version fields, plus configured metadata fields.

        Returns:
            List of field names for VQL SELECT clause
        """
        # Required fields for extraction API
        required = ["id", "major_version_number__v", "minor_version_number__v"]

        # Add configured metadata fields (deduplicate)
        all_fields = required + self.metadata_fields
        return list(dict.fromkeys(all_fields))  # Preserve order, remove duplicates


class ConfigLoader:
    """Loads configuration from environment variables and YAML file."""

    @staticmethod
    def load(config_file: str = "config/config.yaml") -> VaultConfig:
        """
        Load configuration from environment and YAML file.

        Args:
            config_file: Path to YAML configuration file

        Returns:
            VaultConfig instance

        Raises:
            FileNotFoundError: If config file doesn't exist
            ValueError: If required environment variables are missing
        """
        # Load environment variables from .env file
        load_dotenv()

        # Load environment variables
        vault_url = os.getenv("VEEVA_VAULT_URL")
        username = os.getenv("VEEVA_USERNAME")
        password = os.getenv("VEEVA_PASSWORD")
        api_version = os.getenv("VEEVA_API_VERSION", "v24.1")

        # Validate required environment variables
        if not vault_url:
            raise ValueError("VEEVA_VAULT_URL environment variable is required")
        if not username:
            raise ValueError("VEEVA_USERNAME environment variable is required")
        if not password:
            raise ValueError("VEEVA_PASSWORD environment variable is required")

        # Load YAML configuration
        config_path = Path(config_file)
        if not config_path.exists():
            raise FileNotFoundError(f"Configuration file not found: {config_file}")

        with open(config_path, 'r') as f:
            yaml_config = yaml.safe_load(f)

        # Parse YAML sections
        export_config = ExportConfig(**yaml_config.get("export", {}))
        output_config = OutputConfig(**yaml_config.get("output", {}))
        operation_config = OperationConfig(**yaml_config.get("operation", {}))

        # Build complete configuration
        return VaultConfig(
            vault_url=vault_url.rstrip('/'),  # Remove trailing slash
            username=username,
            password=password,
            api_version=api_version,
            studies=yaml_config.get("studies", []),
            metadata_fields=yaml_config.get("metadata_fields", []),
            file_naming_pattern=yaml_config.get("file_naming_pattern", "{type__v}_{subtype__v}_{classification__v}"),
            export=export_config,
            output=output_config,
            operation=operation_config,
        )

    @staticmethod
    def validate(config: VaultConfig) -> list[str]:
        """
        Validate configuration and return list of warnings/issues.

        Args:
            config: Configuration to validate

        Returns:
            List of validation warnings (empty if all valid)
        """
        warnings = []

        # Validate studies list
        if not config.studies:
            warnings.append("No studies configured - export will be empty")

        # Validate batch size
        if config.operation.batch_size > 10000:
            warnings.append("Batch size exceeds Veeva limit of 10,000 - will be clamped")

        # Validate download threads
        if config.operation.download_threads > 10:
            warnings.append("Download threads exceed Veeva limit of 10 - will be clamped to 10")
        elif config.operation.download_threads < 1:
            warnings.append("Download threads must be at least 1 - will be set to 1")

        # Validate polling interval
        if config.operation.polling_interval_seconds < 1:
            warnings.append("Polling interval too short - will be set to 1 second minimum")

        # Validate file naming pattern
        if not config.file_naming_pattern:
            warnings.append("File naming pattern is empty - will use document ID as filename")

        # Check metadata fields in naming pattern
        pattern_fields = set()
        import re
        for match in re.finditer(r'\{(\w+)\}', config.file_naming_pattern):
            pattern_fields.add(match.group(1))

        missing_fields = pattern_fields - set(config.metadata_fields)
        if missing_fields:
            warnings.append(
                f"File naming pattern uses fields not in metadata_fields: {missing_fields}. "
                "These will be replaced with 'UNKNOWN'."
            )

        return warnings
