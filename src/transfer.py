"""
Veeva Vault file transfer and download management.
Handles multi-threaded file downloads with resume capability.
"""

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Optional

import requests
from tqdm import tqdm

from .auth import VeevaAuthManager
from .utils import sanitize_filename, format_file_size


@dataclass
class DownloadReport:
    """Report of download operation results."""
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    total_bytes: int = 0

    def __str__(self) -> str:
        return (
            f"Download Report: {self.succeeded}/{self.total} succeeded, "
            f"{self.failed} failed, {self.skipped} skipped, "
            f"{format_file_size(self.total_bytes)} downloaded"
        )


class FileDownloadError(Exception):
    """Raised when file download fails."""
    pass


class FileDownloadManager:
    """
    Manages multi-threaded file downloads from Veeva Vault.
    Supports resume capability and concurrent transfers.
    """

    def __init__(
        self,
        auth: VeevaAuthManager,
        num_threads: int = 10,
        resume_downloads: bool = True
    ):
        """
        Initialize file download manager.

        Args:
            auth: Authentication manager
            num_threads: Number of concurrent download threads (max 10 per Veeva)
            resume_downloads: Skip files that already exist locally
        """
        self.auth = auth
        self.num_threads = min(num_threads, 10)  # Enforce Veeva limit
        self.resume_downloads = resume_downloads
        self.logger = logging.getLogger("vault_export")
        self._download_lock = Lock()  # Thread-safe progress updates

    @property
    def download_url(self) -> str:
        """Get file staging download endpoint base URL."""
        return f"{self.auth.base_url}/vobjects/staging/content"

    def build_download_url(self, file_path: str) -> str:
        """
        Build complete download URL for a file.

        Args:
            file_path: File path from extraction result (e.g., /u1001/job_id/doc_id/file.pdf)

        Returns:
            Complete download URL with path parameter
        """
        return f"{self.download_url}?path={file_path}"

    def generate_local_filename(
        self,
        pattern: str,
        metadata: dict,
        doc_id: str
    ) -> str:
        """
        Generate local filename from pattern and metadata.

        Args:
            pattern: Filename pattern with {field} placeholders
            metadata: Document metadata dictionary
            doc_id: Document ID (fallback/collision resolver)

        Returns:
            Sanitized filename
        """
        # Extract original extension from filename__v or file path
        original_filename = metadata.get("filename__v", "")
        extension = ""
        if original_filename:
            extension = Path(original_filename).suffix
        elif "file" in metadata:
            extension = Path(metadata["file"]).suffix

        # Replace pattern fields with metadata values
        filename = pattern
        field_pattern = re.compile(r'\{(\w+)\}')

        for match in field_pattern.finditer(pattern):
            field_name = match.group(1)
            value = metadata.get(field_name, "UNKNOWN")

            # Handle None or empty values
            if value is None or value == "":
                value = "UNKNOWN"

            # Sanitize the value
            value = sanitize_filename(str(value))
            filename = filename.replace(f"{{{field_name}}}", value)

        # Sanitize complete filename
        filename = sanitize_filename(filename)

        # Append document ID to handle collisions
        base_name = f"{filename}_{doc_id}"

        # Add extension
        full_name = f"{base_name}{extension}" if extension else base_name

        return full_name

    def download_file(
        self,
        result: dict,
        output_dir: Path,
        filename_pattern: str
    ) -> tuple[bool, str, Optional[str]]:
        """
        Download a single file.

        Args:
            result: Extraction result record with 'file' path and metadata
            output_dir: Output directory path
            filename_pattern: Filename pattern

        Returns:
            Tuple of (success: bool, local_path: str, error_message: str or None)
        """
        doc_id = result.get("id", "unknown")
        file_path = result.get("file")
        response_status = result.get("responseStatus")

        # Check if extraction succeeded for this document
        if response_status != "SUCCESS" or not file_path:
            error_msg = "File not available in extraction results"
            if "errors" in result and result["errors"]:
                error_msg = result["errors"][0].get("message", error_msg)
            self.logger.warning(f"Skipping document {doc_id}: {error_msg}")
            return False, "", error_msg

        # Generate local filename
        local_filename = self.generate_local_filename(filename_pattern, result, doc_id)
        local_path = output_dir / local_filename

        # Check if file already exists (resume capability)
        if self.resume_downloads and local_path.exists():
            file_size = local_path.stat().st_size
            self.logger.debug(f"Skipping existing file: {local_filename} ({format_file_size(file_size)})")
            return True, str(local_path), None  # Success (already downloaded)

        # Download file
        try:
            download_url = self.build_download_url(file_path)
            self.logger.debug(f"Downloading {doc_id}: {download_url} -> {local_filename}")

            # Make authenticated request
            response = self.auth.make_request(
                "GET",
                download_url,
                stream=True  # Stream large files
            )
            response.raise_for_status()

            # Write to file
            with open(local_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:  # Filter out keep-alive chunks
                        f.write(chunk)

            file_size = local_path.stat().st_size
            self.logger.debug(f"Downloaded {local_filename} ({format_file_size(file_size)})")
            return True, str(local_path), None

        except Exception as e:
            error_msg = f"Download failed: {str(e)}"
            self.logger.error(f"Failed to download {doc_id}: {error_msg}")
            # Clean up partial file
            if local_path.exists():
                try:
                    local_path.unlink()
                except Exception:
                    pass
            return False, str(local_path), error_msg

    def download_files(
        self,
        results: list[dict],
        output_dir: str,
        filename_pattern: str,
        downloaded_ids: set[str] = None
    ) -> DownloadReport:
        """
        Download multiple files using thread pool.

        Args:
            results: List of extraction results with file paths
            output_dir: Output directory path
            filename_pattern: Filename pattern for local files
            downloaded_ids: Set of already-downloaded document IDs (for resume)

        Returns:
            DownloadReport with statistics
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        downloaded_ids = downloaded_ids or set()

        # Filter out already-downloaded documents
        pending_results = [
            r for r in results
            if r.get("id") not in downloaded_ids
        ]

        if not pending_results:
            self.logger.info("No files to download (all already downloaded)")
            return DownloadReport(
                total=len(results),
                skipped=len(results)
            )

        self.logger.info(
            f"Downloading {len(pending_results)} file(s) using {self.num_threads} thread(s)"
        )

        report = DownloadReport(total=len(pending_results))

        # Create progress bar
        with tqdm(total=len(pending_results), desc="Downloading files", unit="file") as pbar:
            # Download files concurrently
            with ThreadPoolExecutor(max_workers=self.num_threads) as executor:
                # Submit all download tasks
                future_to_result = {
                    executor.submit(
                        self.download_file,
                        result,
                        output_path,
                        filename_pattern
                    ): result
                    for result in pending_results
                }

                # Process completed downloads
                for future in as_completed(future_to_result):
                    result = future_to_result[future]
                    doc_id = result.get("id", "unknown")

                    try:
                        success, local_path, error_msg = future.result()

                        with self._download_lock:
                            if success:
                                # Check if it was a skip (already existed)
                                if self.resume_downloads and Path(local_path).exists():
                                    # File existed before download
                                    stat_result = Path(local_path).stat()
                                    # If file was just created, it's a new download
                                    if error_msg is None:  # No error means we just downloaded it
                                        report.succeeded += 1
                                        report.total_bytes += stat_result.st_size
                                    else:
                                        report.skipped += 1
                                else:
                                    report.succeeded += 1
                                    if Path(local_path).exists():
                                        report.total_bytes += Path(local_path).stat().st_size
                            else:
                                report.failed += 1
                                # Log to error file handled by main

                            pbar.update(1)

                    except Exception as e:
                        with self._download_lock:
                            report.failed += 1
                            self.logger.error(f"Download task failed for {doc_id}: {e}")
                            pbar.update(1)

        self.logger.info(str(report))
        return report

    def download_single_file_with_resume(
        self,
        result: dict,
        output_dir: Path,
        filename_pattern: str
    ) -> tuple[bool, str, Optional[str]]:
        """
        Download a single file with HTTP Range support for resume.
        (Advanced feature for very large files - not used in basic implementation)

        Args:
            result: Extraction result record
            output_dir: Output directory
            filename_pattern: Filename pattern

        Returns:
            Tuple of (success, local_path, error_message)
        """
        doc_id = result.get("id", "unknown")
        file_path = result.get("file")

        if not file_path:
            return False, "", "No file path in result"

        local_filename = self.generate_local_filename(filename_pattern, result, doc_id)
        local_path = output_dir / local_filename

        try:
            # Check if partial file exists
            start_byte = 0
            if local_path.exists():
                start_byte = local_path.stat().st_size
                self.logger.debug(f"Resuming download from byte {start_byte}")

            # Build download URL
            download_url = self.build_download_url(file_path)

            # Make request with Range header if resuming
            headers = {}
            if start_byte > 0:
                headers["Range"] = f"bytes={start_byte}-"

            response = self.auth.make_request(
                "GET",
                download_url,
                stream=True,
                headers=headers
            )
            response.raise_for_status()

            # Append or write
            mode = 'ab' if start_byte > 0 else 'wb'
            with open(local_path, mode) as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)

            self.logger.debug(f"Downloaded {local_filename}")
            return True, str(local_path), None

        except Exception as e:
            return False, str(local_path), str(e)
