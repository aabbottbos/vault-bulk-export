"""
Veeva Vault Query Language (VQL) executor.
Handles VQL queries, pagination, study name resolution, and document discovery.
"""

import logging
from typing import Iterator, Optional

from tqdm import tqdm

from .auth import VeevaAuthManager, requires_auth
from .utils import retry_with_backoff


class VQLQueryError(Exception):
    """Raised when VQL query fails."""
    pass


class VQLQueryExecutor:
    """
    Executes VQL queries against Veeva Vault.
    Handles pagination and study name resolution.
    """

    def __init__(self, auth: VeevaAuthManager):
        """
        Initialize VQL query executor.

        Args:
            auth: Authentication manager
        """
        self.auth = auth
        self.logger = logging.getLogger("vault_export")

    @property
    def query_url(self) -> str:
        """Get VQL query endpoint URL."""
        return f"{self.auth.base_url}/query"

    @requires_auth
    @retry_with_backoff(max_attempts=3, backoff_seconds=5.0)
    def execute_query(self, query: str) -> dict:
        """
        Execute a VQL query and return the response.

        Args:
            query: VQL query string

        Returns:
            Response data dictionary

        Raises:
            VQLQueryError: If query fails
        """
        self.logger.debug(f"Executing VQL: {query}")

        response = self.auth.make_request(
            "POST",
            self.query_url,
            data={"q": query},
            headers={"Content-Type": "application/x-www-form-urlencoded"}
        )

        try:
            response.raise_for_status()
            data = response.json()

            if data.get("responseStatus") != "SUCCESS":
                errors = data.get("errors", [])
                error_msg = errors[0].get("message", "Unknown error") if errors else "Unknown error"
                raise VQLQueryError(f"Query failed: {error_msg}")

            return data

        except Exception as e:
            self.logger.error(f"VQL query failed: {e}")
            raise VQLQueryError(f"Query execution failed: {e}")

    def execute_paginated_query(self, query: str) -> Iterator[dict]:
        """
        Execute a VQL query and yield all results across all pages.

        Args:
            query: VQL query string

        Yields:
            Individual result records

        Raises:
            VQLQueryError: If query fails
        """
        page_num = 0
        total_records = None
        records_yielded = 0

        # Execute initial query
        data = self.execute_query(query)
        response_details = data.get("responseDetails", {})
        total_records = response_details.get("total", 0)

        self.logger.info(f"Query returned {total_records} total records")

        # Create progress bar for pagination
        with tqdm(total=total_records, desc="Fetching records", unit="records") as pbar:
            # Process first page
            records = data.get("data", [])
            for record in records:
                yield record
                records_yielded += 1
            pbar.update(len(records))

            # Process subsequent pages
            next_page = response_details.get("next_page")
            while next_page:
                page_num += 1
                self.logger.debug(f"Fetching page {page_num + 1}, next_page: {next_page}")

                # Fetch next page
                response = self.auth.make_request("GET", next_page)
                response.raise_for_status()
                data = response.json()

                if data.get("responseStatus") != "SUCCESS":
                    raise VQLQueryError(f"Pagination failed on page {page_num + 1}")

                # Yield records from this page
                records = data.get("data", [])
                for record in records:
                    yield record
                    records_yielded += 1
                pbar.update(len(records))

                # Get next page URL
                response_details = data.get("responseDetails", {})
                next_page = response_details.get("next_page")

        self.logger.info(f"Retrieved {records_yielded} records across {page_num + 1} page(s)")

    @requires_auth
    def resolve_study_names(self, study_names: list[str]) -> dict[str, str]:
        """
        Resolve study names to their internal Vault IDs.

        Args:
            study_names: List of study names (e.g., ["CLIN-101", "CLIN-102"])

        Returns:
            Dictionary mapping study name to study ID

        Raises:
            VQLQueryError: If query fails
        """
        if not study_names:
            return {}

        self.logger.info(f"Resolving {len(study_names)} study name(s) to IDs")

        # Build IN clause for query
        names_clause = ", ".join(f"'{name}'" for name in study_names)
        query = f"SELECT id, name__v FROM study__v WHERE name__v IN ({names_clause})"

        # Execute query
        results = list(self.execute_paginated_query(query))

        # Build mapping
        study_map = {record["name__v"]: record["id"] for record in results}

        # Check for missing studies
        missing_studies = set(study_names) - set(study_map.keys())
        if missing_studies:
            self.logger.warning(f"Studies not found in Vault: {missing_studies}")

        self.logger.info(f"Resolved {len(study_map)} study ID(s): {study_map}")
        return study_map

    @requires_auth
    def query_documents(
        self,
        study_ids: list[str],
        metadata_fields: list[str],
        document_status: Optional[str] = None
    ) -> list[dict]:
        """
        Query documents for given studies with specified metadata fields.

        Args:
            study_ids: List of study IDs to filter by
            metadata_fields: List of metadata field names to retrieve
            document_status: Optional document status filter (e.g., "Steady")

        Returns:
            List of document records with metadata

        Raises:
            VQLQueryError: If query fails
        """
        if not study_ids:
            self.logger.warning("No study IDs provided - query will return no results")
            return []

        # Build SELECT clause (deduplicate fields)
        unique_fields = list(dict.fromkeys(metadata_fields))  # Preserve order
        select_clause = ", ".join(unique_fields)

        # Build WHERE clause
        study_ids_clause = ", ".join(f"'{sid}'" for sid in study_ids)
        where_clauses = [f"study__v IN ({study_ids_clause})"]

        if document_status:
            where_clauses.append(f"status__v = '{document_status}'")

        where_clause = " AND ".join(where_clauses)

        # Build complete query
        query = f"SELECT {select_clause} FROM documents WHERE {where_clause}"

        self.logger.info(f"Querying documents from {len(study_ids)} study/studies")
        self.logger.debug(f"Document query: {query}")

        # Execute paginated query and collect all results
        documents = list(self.execute_paginated_query(query))

        self.logger.info(f"Found {len(documents)} document(s) matching criteria")
        return documents

    @requires_auth
    def get_document_count(
        self,
        study_ids: list[str],
        document_status: Optional[str] = None
    ) -> int:
        """
        Get count of documents without fetching all data (optimization).

        Args:
            study_ids: List of study IDs to filter by
            document_status: Optional document status filter

        Returns:
            Total count of matching documents

        Raises:
            VQLQueryError: If query fails
        """
        if not study_ids:
            return 0

        # Build WHERE clause
        study_ids_clause = ", ".join(f"'{sid}'" for sid in study_ids)
        where_clauses = [f"study__v IN ({study_ids_clause})"]

        if document_status:
            where_clauses.append(f"status__v = '{document_status}'")

        where_clause = " AND ".join(where_clauses)

        # Query for just ID (minimal data transfer)
        query = f"SELECT id FROM documents WHERE {where_clause}"

        # Execute query and get count from response details
        data = self.execute_query(query)
        total = data.get("responseDetails", {}).get("total", 0)

        self.logger.info(f"Document count query returned: {total} documents")
        return total
