"""
Main CLI entry point for Veeva Vault bulk export.
Orchestrates the complete extraction pipeline: Authentication → Identification → Extraction → Transfer
"""

import argparse
import logging
import sys
from pathlib import Path

from .auth import VeevaAuthManager, AuthenticationError
from .config import ConfigLoader, VaultConfig
from .extraction import ExtractionJobManager, ExtractionJobError
from .metadata import ManifestGenerator
from .transfer import FileDownloadManager
from .utils import ResumeStateManager, setup_logging
from .vql import VQLQueryExecutor, VQLQueryError


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Veeva Vault Bulk Export - Extract TMF documents for AI training",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Basic usage (uses config/config.yaml)
  python -m src.main

  # Use custom config file
  python -m src.main --config custom_config.yaml

  # Fresh run (ignore resume state)
  python -m src.main --fresh

  # Dry run (query only, no download)
  python -m src.main --dry-run

  # Override log level
  python -m src.main --log-level DEBUG
        """
    )

    parser.add_argument(
        "--config",
        default="config/config.yaml",
        help="Path to configuration file (default: config/config.yaml)"
    )

    parser.add_argument(
        "--fresh",
        action="store_true",
        help="Ignore resume state and start fresh"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Query documents only, do not download (for testing)"
    )

    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Override log level from config"
    )

    return parser.parse_args()


def print_banner():
    """Print application banner."""
    banner = """
╔══════════════════════════════════════════════════════════════╗
║         Veeva Vault Bulk Export - TMF Document Export       ║
║                  For AI Model Training                       ║
╚══════════════════════════════════════════════════════════════╝
    """
    print(banner)


def validate_config(config: VaultConfig, logger: logging.Logger) -> bool:
    """
    Validate configuration and log warnings.

    Args:
        config: Configuration to validate
        logger: Logger instance

    Returns:
        True if valid, False if critical errors
    """
    warnings = ConfigLoader.validate(config)

    if warnings:
        logger.warning("Configuration validation warnings:")
        for warning in warnings:
            logger.warning(f"  - {warning}")

    return True  # No critical errors in current validation


def main():
    """Main execution function."""
    # Parse arguments
    args = parse_args()

    # Print banner
    print_banner()

    try:
        # Load configuration
        print(f"Loading configuration from: {args.config}")
        config = ConfigLoader.load(args.config)

        # Setup logging
        log_level = args.log_level or config.operation.log_level
        logger = setup_logging(log_level, config.output.error_log)
        logger.info("=" * 80)
        logger.info("Veeva Vault Bulk Export - Starting")
        logger.info("=" * 80)

        # Validate configuration
        if not validate_config(config, logger):
            logger.error("Configuration validation failed")
            return 1

        logger.info(f"Configuration loaded: {len(config.studies)} studies configured")

        # Initialize resume state manager
        resume_manager = ResumeStateManager(config.output.resume_state_file)
        if args.fresh:
            logger.info("Fresh run requested - clearing resume state")
            resume_manager.clear()

        resume_state = resume_manager.load()

        # ====================================================================
        # PHASE 1: AUTHENTICATION
        # ====================================================================
        logger.info("-" * 80)
        logger.info("PHASE 1: AUTHENTICATION")
        logger.info("-" * 80)

        auth = VeevaAuthManager(
            vault_url=config.vault_url,
            username=config.username,
            password=config.password,
            api_version=config.api_version
        )

        try:
            auth.authenticate()
        except AuthenticationError as e:
            logger.error(f"Authentication failed: {e}")
            logger.error("Please check your credentials in the .env file")
            return 1

        # ====================================================================
        # PHASE 2: IDENTIFICATION (VQL Query)
        # ====================================================================
        logger.info("-" * 80)
        logger.info("PHASE 2: IDENTIFICATION")
        logger.info("-" * 80)

        vql = VQLQueryExecutor(auth)

        # Step 2a: Resolve study names to IDs
        logger.info(f"Resolving {len(config.studies)} study name(s) to IDs...")
        try:
            study_map = vql.resolve_study_names(config.studies)
        except VQLQueryError as e:
            logger.error(f"Failed to resolve study names: {e}")
            return 1

        if not study_map:
            logger.error("No valid studies found - check study names in config")
            return 1

        study_ids = list(study_map.values())
        logger.info(f"Resolved {len(study_ids)} study ID(s): {study_map}")

        # Step 2b: Query documents with metadata
        logger.info("Querying documents...")
        try:
            documents = vql.query_documents(
                study_ids=study_ids,
                metadata_fields=config.get_required_fields(),
                document_status=config.export.document_status
            )
        except VQLQueryError as e:
            logger.error(f"Failed to query documents: {e}")
            return 1

        if not documents:
            logger.warning("No documents found matching criteria")
            return 0

        logger.info(f"Found {len(documents)} document(s) to export")

        # Dry run - stop here if requested
        if args.dry_run:
            logger.info("=" * 80)
            logger.info("DRY RUN - Stopping before extraction")
            logger.info(f"Would export {len(documents)} documents")
            logger.info("=" * 80)
            return 0

        # ====================================================================
        # PHASE 3: EXTRACTION (Job Submission & Polling)
        # ====================================================================
        logger.info("-" * 80)
        logger.info("PHASE 3: EXTRACTION")
        logger.info("-" * 80)

        extractor = ExtractionJobManager(
            auth=auth,
            export_params=config.get_export_params(),
            batch_size=config.operation.batch_size,
            polling_interval=config.operation.polling_interval_seconds
        )

        try:
            extraction_results = extractor.process_documents(
                documents=documents,
                merge_metadata=True  # Merge original metadata into results
            )
        except ExtractionJobError as e:
            logger.error(f"Extraction failed: {e}")
            return 1

        logger.info(f"Extraction complete: {len(extraction_results)} results")

        # ====================================================================
        # PHASE 4: TRANSFER (Multi-threaded Download)
        # ====================================================================
        logger.info("-" * 80)
        logger.info("PHASE 4: TRANSFER")
        logger.info("-" * 80)

        downloader = FileDownloadManager(
            auth=auth,
            num_threads=config.operation.download_threads,
            resume_downloads=True
        )

        # Get already-downloaded document IDs from resume state
        downloaded_ids = set(resume_state.get("downloaded_document_ids", []))

        logger.info(f"Downloading files to: {config.output.directory}")
        download_report = downloader.download_files(
            results=extraction_results,
            output_dir=config.output.directory,
            filename_pattern=config.file_naming_pattern,
            downloaded_ids=downloaded_ids
        )

        # Update resume state with newly downloaded documents
        for result in extraction_results:
            doc_id = result.get("id")
            if doc_id and result.get("responseStatus") == "SUCCESS":
                resume_state = resume_manager.add_downloaded_document(doc_id, resume_state)

        # ====================================================================
        # PHASE 5: MANIFEST GENERATION
        # ====================================================================
        logger.info("-" * 80)
        logger.info("PHASE 5: MANIFEST GENERATION")
        logger.info("-" * 80)

        manifest_gen = ManifestGenerator()

        # Build local paths and download statuses for manifest
        local_paths = {}
        download_statuses = {}

        for result in extraction_results:
            doc_id = result.get("id")
            if not doc_id:
                continue

            # Generate what the local filename would be
            local_filename = downloader.generate_local_filename(
                config.file_naming_pattern,
                result,
                doc_id
            )
            local_path = Path(config.output.directory) / local_filename

            local_paths[doc_id] = str(local_path)

            # Determine download status
            if result.get("responseStatus") == "SUCCESS":
                if local_path.exists():
                    download_statuses[doc_id] = (True, None)
                else:
                    download_statuses[doc_id] = (False, "File not downloaded")
            else:
                error_msg = "Unknown error"
                if "errors" in result and result["errors"]:
                    error_msg = result["errors"][0].get("message", error_msg)
                download_statuses[doc_id] = (False, error_msg)

        # Generate manifest
        manifest_gen.generate_manifest(
            results=extraction_results,
            output_file=config.output.manifest_file,
            metadata_fields=config.get_required_fields(),
            local_paths=local_paths,
            download_statuses=download_statuses
        )

        # ====================================================================
        # SUMMARY
        # ====================================================================
        logger.info("=" * 80)
        logger.info("EXPORT COMPLETE")
        logger.info("=" * 80)
        logger.info(f"Total documents queried:   {len(documents)}")
        logger.info(f"Extraction results:        {len(extraction_results)}")
        logger.info(f"Files downloaded:          {download_report.succeeded}")
        logger.info(f"Files failed:              {download_report.failed}")
        logger.info(f"Files skipped (existing):  {download_report.skipped}")
        logger.info(f"Total data transferred:    {download_report.total_bytes:,} bytes")
        logger.info(f"Output directory:          {config.output.directory}")
        logger.info(f"Manifest file:             {config.output.manifest_file}")
        logger.info(f"Error log:                 {config.output.error_log}")
        logger.info("=" * 80)

        if download_report.failed > 0:
            logger.warning(f"⚠️  {download_report.failed} file(s) failed to download. Check the error log.")
            return 1

        logger.info("✅ Export completed successfully!")
        return 0

    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        print("Please check your .env file configuration", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n\nExport interrupted by user", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"FATAL ERROR: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
