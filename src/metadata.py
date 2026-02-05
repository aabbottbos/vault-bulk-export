"""
Metadata manifest generation for exported documents.
Creates CSV manifests mapping local files to Veeva Vault metadata.
"""

import csv
import logging
from pathlib import Path
from typing import Optional


class ManifestGenerator:
    """
    Generates CSV manifests for exported documents.
    Maps local files to their Veeva Vault metadata.
    """

    def __init__(self):
        """Initialize manifest generator."""
        self.logger = logging.getLogger("vault_export")

    def generate_manifest(
        self,
        results: list[dict],
        output_file: str,
        metadata_fields: list[str],
        local_paths: dict[str, str] = None,
        download_statuses: dict[str, tuple[bool, Optional[str]]] = None
    ):
        """
        Generate a CSV manifest file for exported documents.

        Args:
            results: List of extraction results with metadata
            output_file: Path to output CSV file
            metadata_fields: List of metadata field names to include
            local_paths: Dict mapping document ID to local file path
            download_statuses: Dict mapping document ID to (success, error_message)
        """
        if not results:
            self.logger.warning("No results to write to manifest")
            return

        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        local_paths = local_paths or {}
        download_statuses = download_statuses or {}

        # Define CSV columns
        # Always include: local_filename, veeva_document_id, major_version, minor_version
        standard_columns = [
            "local_filename",
            "veeva_document_id",
            "major_version",
            "minor_version"
        ]

        # Add configured metadata fields (avoid duplicates)
        metadata_columns = [
            field for field in metadata_fields
            if field not in ["id", "major_version_number__v", "minor_version_number__v"]
        ]

        # Add status columns
        status_columns = ["download_status", "error_message"]

        # Complete column list
        columns = standard_columns + metadata_columns + status_columns

        self.logger.info(f"Generating manifest: {output_file}")
        self.logger.debug(f"Manifest columns: {columns}")

        # Write CSV
        with open(output_path, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction='ignore')
            writer.writeheader()

            for result in results:
                doc_id = result.get("id", "")

                # Get download status
                success, error_msg = download_statuses.get(doc_id, (None, None))
                if success is True:
                    download_status = "SUCCESS"
                elif success is False:
                    download_status = "FAILED"
                else:
                    download_status = "UNKNOWN"

                # Build row
                row = {
                    "local_filename": local_paths.get(doc_id, ""),
                    "veeva_document_id": doc_id,
                    "major_version": result.get("major_version_number__v", ""),
                    "minor_version": result.get("minor_version_number__v", ""),
                    "download_status": download_status,
                    "error_message": error_msg or ""
                }

                # Add metadata fields
                for field in metadata_columns:
                    row[field] = result.get(field, "")

                writer.writerow(row)

        self.logger.info(f"Manifest written: {output_file} ({len(results)} records)")

    def append_to_manifest(
        self,
        result: dict,
        output_file: str,
        metadata_fields: list[str],
        local_path: str = "",
        download_status: str = "UNKNOWN",
        error_message: str = ""
    ):
        """
        Append a single record to the manifest (for incremental writing).

        Args:
            result: Extraction result with metadata
            output_file: Path to CSV manifest file
            metadata_fields: List of metadata field names
            local_path: Local file path
            download_status: Download status (SUCCESS, FAILED, SKIPPED)
            error_message: Error message if download failed
        """
        output_path = Path(output_file)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        # Define columns (same as generate_manifest)
        standard_columns = [
            "local_filename",
            "veeva_document_id",
            "major_version",
            "minor_version"
        ]

        metadata_columns = [
            field for field in metadata_fields
            if field not in ["id", "major_version_number__v", "minor_version_number__v"]
        ]

        status_columns = ["download_status", "error_message"]
        columns = standard_columns + metadata_columns + status_columns

        # Check if file exists (write header if new)
        file_exists = output_path.exists()

        with open(output_path, 'a', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=columns, extrasaction='ignore')

            if not file_exists:
                writer.writeheader()

            # Build row
            row = {
                "local_filename": local_path,
                "veeva_document_id": result.get("id", ""),
                "major_version": result.get("major_version_number__v", ""),
                "minor_version": result.get("minor_version_number__v", ""),
                "download_status": download_status,
                "error_message": error_message
            }

            # Add metadata fields
            for field in metadata_columns:
                row[field] = result.get(field, "")

            writer.writerow(row)

    def read_manifest(self, manifest_file: str) -> list[dict]:
        """
        Read existing manifest file.

        Args:
            manifest_file: Path to CSV manifest file

        Returns:
            List of manifest records as dictionaries
        """
        manifest_path = Path(manifest_file)
        if not manifest_path.exists():
            self.logger.warning(f"Manifest file not found: {manifest_file}")
            return []

        records = []
        with open(manifest_path, 'r', newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                records.append(row)

        self.logger.info(f"Read {len(records)} records from manifest: {manifest_file}")
        return records

    def get_downloaded_ids(self, manifest_file: str) -> set[str]:
        """
        Get set of document IDs that were successfully downloaded.

        Args:
            manifest_file: Path to CSV manifest file

        Returns:
            Set of document IDs with download_status = SUCCESS
        """
        records = self.read_manifest(manifest_file)
        downloaded_ids = {
            record["veeva_document_id"]
            for record in records
            if record.get("download_status") == "SUCCESS"
        }

        self.logger.info(f"Found {len(downloaded_ids)} previously downloaded documents")
        return downloaded_ids
