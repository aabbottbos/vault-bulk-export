"""
Veeva Vault file extraction job management.
Handles job submission, polling, and result retrieval for document extraction.
"""

import json
import logging
import time
from enum import Enum
from typing import Iterator, Optional

from tqdm import tqdm

from .auth import VeevaAuthManager, requires_auth
from .utils import retry_with_backoff


class JobStatus(Enum):
    """Job status enumeration."""
    QUEUED = "QUEUED"
    IN_PROGRESS = "IN_PROGRESS"
    SUCCESS = "SUCCESS"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"
    FAILED = "FAILED"


class ExtractionJobError(Exception):
    """Raised when extraction job fails."""
    pass


class ExtractionJobManager:
    """
    Manages Veeva Vault document extraction jobs.
    Handles job submission, status polling, and result retrieval.
    """

    def __init__(
        self,
        auth: VeevaAuthManager,
        export_params: dict[str, str],
        batch_size: int = 10000,
        polling_interval: int = 10
    ):
        """
        Initialize extraction job manager.

        Args:
            auth: Authentication manager
            export_params: Export parameters (source, renditions, text)
            batch_size: Maximum documents per job (Veeva limit: 10,000)
            polling_interval: Seconds between job status checks
        """
        self.auth = auth
        self.export_params = export_params
        self.batch_size = min(batch_size, 10000)  # Enforce Veeva limit
        self.polling_interval = max(polling_interval, 1)  # Minimum 1 second
        self.logger = logging.getLogger("vault_export")

    @property
    def extraction_url(self) -> str:
        """Get file extraction endpoint URL."""
        # Build query parameters
        params = "&".join(f"{k}={v}" for k, v in self.export_params.items())
        return f"{self.auth.base_url}/objects/documents/versions/batch/actions/fileextract?{params}"

    def job_status_url(self, job_id: str) -> str:
        """Get job status endpoint URL."""
        return f"{self.auth.base_url}/services/jobs/{job_id}"

    def job_results_url(self, job_id: str) -> str:
        """Get job results endpoint URL."""
        return f"{self.auth.base_url}/objects/documents/batch/actions/fileextract/{job_id}/results"

    def chunk_documents(self, documents: list[dict]) -> Iterator[list[dict]]:
        """
        Split documents into batches for job submission.

        Args:
            documents: List of document records

        Yields:
            Batches of documents (up to batch_size each)
        """
        for i in range(0, len(documents), self.batch_size):
            yield documents[i:i + self.batch_size]

    @requires_auth
    @retry_with_backoff(max_attempts=3, backoff_seconds=5.0)
    def submit_job(self, documents: list[dict], batch_num: int = 1, total_batches: int = 1) -> str:
        """
        Submit a file extraction job for a batch of documents.

        Args:
            documents: List of document records (max 10,000)
            batch_num: Batch number for logging
            total_batches: Total number of batches for logging

        Returns:
            Job ID

        Raises:
            ExtractionJobError: If job submission fails
        """
        # Build payload: list of {id, major_version_number__v, minor_version_number__v}
        payload = [
            {
                "id": doc["id"],
                "major_version_number__v": doc["major_version_number__v"],
                "minor_version_number__v": doc["minor_version_number__v"]
            }
            for doc in documents
        ]

        self.logger.info(
            f"Submitting extraction job for batch {batch_num}/{total_batches} "
            f"({len(payload)} documents)"
        )
        self.logger.debug(f"Job payload sample: {payload[:2]}...")

        # Submit job
        response = self.auth.make_request(
            "POST",
            self.extraction_url,
            json=payload,
            headers={"Content-Type": "application/json"}
        )

        try:
            response.raise_for_status()
            data = response.json()

            if data.get("responseStatus") != "SUCCESS":
                errors = data.get("errors", [])
                error_msg = errors[0].get("message", "Unknown error") if errors else "Unknown error"
                raise ExtractionJobError(f"Job submission failed: {error_msg}")

            job_id = data.get("job_id")
            if not job_id:
                raise ExtractionJobError("No job_id in response")

            self.logger.info(f"Job submitted successfully: {job_id}")
            return job_id

        except Exception as e:
            self.logger.error(f"Failed to submit extraction job: {e}")
            raise ExtractionJobError(f"Job submission failed: {e}")

    @requires_auth
    @retry_with_backoff(max_attempts=3, backoff_seconds=5.0)
    def check_job_status(self, job_id: str) -> tuple[JobStatus, dict]:
        """
        Check the status of an extraction job.

        Args:
            job_id: Job ID to check

        Returns:
            Tuple of (JobStatus, full response data)

        Raises:
            ExtractionJobError: If status check fails
        """
        response = self.auth.make_request("GET", self.job_status_url(job_id))

        try:
            response.raise_for_status()
            data = response.json()

            if data.get("responseStatus") != "SUCCESS":
                raise ExtractionJobError(f"Job status check failed for {job_id}")

            status_str = data.get("data", {}).get("status", "UNKNOWN")
            try:
                status = JobStatus(status_str)
            except ValueError:
                self.logger.warning(f"Unknown job status: {status_str}, treating as IN_PROGRESS")
                status = JobStatus.IN_PROGRESS

            return status, data

        except Exception as e:
            self.logger.error(f"Failed to check job status for {job_id}: {e}")
            raise ExtractionJobError(f"Status check failed: {e}")

    def poll_job_until_complete(
        self,
        job_id: str,
        desc: Optional[str] = None
    ) -> JobStatus:
        """
        Poll job status until it reaches a terminal state.

        Args:
            job_id: Job ID to poll
            desc: Optional description for progress bar

        Returns:
            Final job status

        Raises:
            ExtractionJobError: If job fails
        """
        desc = desc or f"Polling job {job_id}"
        self.logger.info(f"Polling job {job_id} (interval: {self.polling_interval}s)")

        with tqdm(desc=desc, bar_format='{desc}: {elapsed}') as pbar:
            while True:
                status, data = self.check_job_status(job_id)

                # Update progress bar with current status
                pbar.set_description(f"{desc} [{status.value}]")

                # Check if terminal state
                if status in [JobStatus.SUCCESS, JobStatus.COMPLETED_WITH_ERRORS, JobStatus.FAILED]:
                    self.logger.info(f"Job {job_id} completed with status: {status.value}")

                    if status == JobStatus.FAILED:
                        error_msg = data.get("data", {}).get("message", "Unknown error")
                        self.logger.error(f"Job {job_id} failed: {error_msg}")
                        raise ExtractionJobError(f"Job failed: {error_msg}")

                    if status == JobStatus.COMPLETED_WITH_ERRORS:
                        self.logger.warning(f"Job {job_id} completed with errors")

                    return status

                # Wait before next poll
                time.sleep(self.polling_interval)

    @requires_auth
    @retry_with_backoff(max_attempts=3, backoff_seconds=5.0)
    def get_job_results(self, job_id: str) -> list[dict]:
        """
        Retrieve extraction job results (file paths and metadata).

        Args:
            job_id: Job ID to get results for

        Returns:
            List of result records with file paths

        Raises:
            ExtractionJobError: If result retrieval fails
        """
        self.logger.info(f"Retrieving results for job {job_id}")

        response = self.auth.make_request("GET", self.job_results_url(job_id))

        try:
            response.raise_for_status()
            data = response.json()

            if data.get("responseStatus") != "SUCCESS":
                raise ExtractionJobError(f"Failed to retrieve results for job {job_id}")

            results = data.get("data", [])
            self.logger.info(f"Retrieved {len(results)} result(s) for job {job_id}")

            # Log any failures
            failures = [r for r in results if r.get("responseStatus") != "SUCCESS"]
            if failures:
                self.logger.warning(f"Job {job_id} had {len(failures)} failed items")
                for failure in failures[:5]:  # Log first 5 failures
                    doc_id = failure.get("id", "unknown")
                    error = failure.get("errors", [{}])[0].get("message", "Unknown error")
                    self.logger.warning(f"  Document {doc_id}: {error}")

            return results

        except Exception as e:
            self.logger.error(f"Failed to retrieve results for job {job_id}: {e}")
            raise ExtractionJobError(f"Result retrieval failed: {e}")

    def process_documents(
        self,
        documents: list[dict],
        merge_metadata: bool = True
    ) -> list[dict]:
        """
        Process all documents through extraction jobs.
        Chunks documents, submits jobs, polls for completion, retrieves results.

        Args:
            documents: List of document records with metadata
            merge_metadata: If True, merge original metadata into results

        Returns:
            List of extraction results with file paths and metadata

        Raises:
            ExtractionJobError: If any job fails critically
        """
        if not documents:
            self.logger.warning("No documents to process")
            return []

        # Build document ID lookup for metadata merging
        doc_metadata = {doc["id"]: doc for doc in documents} if merge_metadata else {}

        # Split into batches
        batches = list(self.chunk_documents(documents))
        total_batches = len(batches)
        self.logger.info(f"Processing {len(documents)} documents in {total_batches} batch(es)")

        all_results = []

        # Process each batch
        for batch_num, batch in enumerate(batches, start=1):
            # Submit job
            job_id = self.submit_job(batch, batch_num, total_batches)

            # Poll until complete
            self.poll_job_until_complete(
                job_id,
                desc=f"Batch {batch_num}/{total_batches}"
            )

            # Get results
            results = self.get_job_results(job_id)

            # Merge original metadata if requested
            if merge_metadata:
                for result in results:
                    doc_id = result.get("id")
                    if doc_id in doc_metadata:
                        # Merge original metadata into result
                        result.update(doc_metadata[doc_id])

            all_results.extend(results)

        self.logger.info(
            f"Extraction complete: {len(all_results)} total results from {total_batches} batch(es)"
        )
        return all_results
