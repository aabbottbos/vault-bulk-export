# Veeva Vault Bulk Export

A Python application for bulk export of TMF (Trial Master File) documents from Veeva Vault for AI model training purposes. This tool implements the asynchronous "Job-Polling-Retrieval" pattern required by the Veeva Vault API.

## Overview

This system extracts large numbers of historical TMF documents from Veeva Vault to build training datasets for AI-powered document classification models. It follows a four-stage pipeline:

1. **Authentication** - Token-based session management with auto-refresh
2. **Identification** - VQL queries to discover documents across studies
3. **Extraction** - Asynchronous job submission and polling
4. **Transfer** - Multi-threaded file download with resume capability

## Features

- ✅ **Bulk Document Export** - Extract thousands of documents efficiently
- ✅ **Multi-threaded Downloads** - Up to 10 concurrent downloads (Veeva maximum)
- ✅ **Resume Capability** - Automatically resume interrupted downloads
- ✅ **Automatic Session Refresh** - Handles 401 errors and re-authenticates
- ✅ **Configurable Metadata** - Capture custom metadata fields in manifest
- ✅ **Progress Tracking** - Visual progress bars with tqdm
- ✅ **CSV Manifest** - Maps local files to Veeva metadata for training pipeline
- ✅ **Comprehensive Logging** - Configurable log levels (DEBUG, INFO, WARNING, ERROR)
- ✅ **Error Handling** - Graceful handling of partial failures

## Prerequisites

- **Python 3.9+** (uses modern type hints)
- **Veeva Vault API Access**
  - Valid integration user credentials
  - API Access permission
  - File Staging Access permission
  - Download Source permission for target documents
- **Network Access** - HTTPS connectivity to Veeva Vault instance

## Installation

### 1. Clone Repository

```bash
git clone <repository-url>
cd vault-bulk-export
```

### 2. Create Virtual Environment

```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables

Copy the example environment file and fill in your credentials:

```bash
cp .env.example .env
```

Edit `.env`:

```bash
VEEVA_VAULT_URL=https://your-vault.veevavault.com
VEEVA_USERNAME=integration.user@company.com
VEEVA_PASSWORD=your_password
VEEVA_API_VERSION=v24.1
```

**⚠️ Security:** Never commit `.env` to version control. It contains sensitive credentials.

### 5. Configure Export Settings

Edit `config/config.yaml` to specify:

- **Studies to export** - Study names (e.g., "CLIN-101", "CLIN-102")
- **Metadata fields** - Which fields to capture (type, classification, etc.)
- **File naming pattern** - How to name downloaded files
- **Operational settings** - Threads, polling interval, log level

See [Configuration Reference](#configuration-reference) for details.

## Usage

### Basic Usage

```bash
python -m src.main
```

This will:
1. Authenticate to Veeva Vault
2. Resolve study names to IDs
3. Query documents matching criteria
4. Submit extraction jobs (batches of 10,000)
5. Poll until jobs complete
6. Download files using 10 concurrent threads
7. Generate CSV manifest

### Command Line Options

```bash
# Use custom config file
python -m src.main --config custom_config.yaml

# Fresh run (ignore resume state)
python -m src.main --fresh

# Dry run (query only, no download)
python -m src.main --dry-run

# Override log level
python -m src.main --log-level DEBUG
```

### Example Workflow

```bash
# 1. Dry run to see how many documents would be exported
python -m src.main --dry-run

# 2. Start export
python -m src.main

# 3. If interrupted, resume from where it left off
python -m src.main

# 4. Check manifest
cat output/manifest.csv
```

## Configuration Reference

### Environment Variables (.env)

| Variable | Description | Example |
|----------|-------------|---------|
| `VEEVA_VAULT_URL` | Base Vault URL | `https://your-vault.veevavault.com` |
| `VEEVA_USERNAME` | Integration user email | `integration.user@company.com` |
| `VEEVA_PASSWORD` | User password | `your_password` |
| `VEEVA_API_VERSION` | API version | `v24.1` |

### YAML Configuration (config/config.yaml)

#### Studies

List of study names to export (will be resolved to internal IDs):

```yaml
studies:
  - "CLIN-101"
  - "CLIN-102"
  - "CLIN-103"
```

#### Export Parameters

Controls what gets extracted:

```yaml
export:
  source: true          # Export source files
  renditions: false     # Export PDF renditions
  text: false           # Export text extractions
  document_status: "Steady"  # Filter by document status
```

#### Metadata Fields

Fields to include in VQL query and manifest CSV:

```yaml
metadata_fields:
  - name__v
  - filename__v
  - ftp_source_location__v
  - study__v
  - type__v
  - subtype__v
  - classification__v
  - format__v
  - document_number__v
```

**Note:** `id`, `major_version_number__v`, and `minor_version_number__v` are always included.

#### File Naming Pattern

Template for local filenames (supports `{field}` substitution):

```yaml
file_naming_pattern: "{type__v}_{subtype__v}_{classification__v}"
```

Missing fields are replaced with `"UNKNOWN"`. Document ID is appended to avoid collisions.

**Example:** `Protocol_Amendment_Zone1_12345.pdf`

#### Output Settings

```yaml
output:
  directory: "./output"
  manifest_file: "./output/manifest.csv"
  error_log: "./logs/errors.log"
  resume_state_file: "./logs/.resume_state.json"
```

#### Operational Parameters

```yaml
operation:
  batch_size: 10000                # Max docs per extraction job (Veeva limit)
  polling_interval_seconds: 10     # Job status polling frequency
  download_threads: 10             # Concurrent downloads (Veeva max)
  log_level: "INFO"                # DEBUG, INFO, WARNING, ERROR
  retry_attempts: 3                # Retry failed API calls
  retry_backoff_seconds: 5         # Initial backoff (exponential)
```

## Output Files

### Downloaded Documents

Files are saved to `output/` (or configured directory) with names based on your pattern:

```
output/
├── Protocol_Amendment_Zone1_12345.pdf
├── Protocol_Amendment_Zone1_12346.pdf
├── ICF_Version2_Zone2_12347.pdf
└── ...
```

### Manifest CSV

`output/manifest.csv` contains metadata for each document:

| Column | Description |
|--------|-------------|
| `local_filename` | Path to downloaded file |
| `veeva_document_id` | Vault document ID |
| `major_version` | Major version number |
| `minor_version` | Minor version number |
| `name__v` | Document name in Vault |
| `type__v` | Document type |
| `subtype__v` | Document subtype |
| `classification__v` | TMF classification |
| `study__v` | Study ID |
| `download_status` | SUCCESS, FAILED, SKIPPED |
| `error_message` | Error details if failed |

This manifest is essential for the AI training pipeline to map files to their metadata.

### Resume State

`.logs/.resume_state.json` tracks progress for interrupted runs:

```json
{
  "completed_jobs": ["job_id_1", "job_id_2"],
  "downloaded_document_ids": ["12345", "67890"],
  "last_updated": "2026-02-05T10:30:00Z"
}
```

To ignore resume state and start fresh, use `--fresh` flag.

### Error Log

`logs/errors.log` contains detailed error information for debugging.

## Architecture

### Execution Flow

```
┌─────────────────┐
│ Authentication  │ POST /api/v24.1/auth
└────────┬────────┘
         │
┌────────▼────────┐
│ Identification  │ POST /api/v24.1/query (VQL)
│  - Resolve      │
│    study names  │
│  - Query docs   │
└────────┬────────┘
         │
┌────────▼────────┐
│  Extraction     │ POST /api/v24.1/objects/documents/versions/
│  - Submit jobs  │      batch/actions/fileextract
│  - Poll status  │ GET  /api/v24.1/services/jobs/{job_id}
│  - Get results  │ GET  /api/v24.1/objects/documents/batch/
└────────┬────────┘      actions/fileextract/{job_id}/results
         │
┌────────▼────────┐
│   Transfer      │ GET  /api/v24.1/vobjects/staging/content
│  - Download     │      ?path={file_path}
│    files (10    │
│    threads)     │
└────────┬────────┘
         │
┌────────▼────────┐
│  Manifest       │ CSV manifest generation
└─────────────────┘
```

### Module Organization

```
src/
├── auth.py         # Authentication & session management
├── config.py       # Configuration loading & validation
├── vql.py          # VQL query execution & pagination
├── extraction.py   # Job submission & polling
├── transfer.py     # Multi-threaded file downloads
├── metadata.py     # Manifest generation
├── utils.py        # Logging, retry, resume state
└── main.py         # CLI entry point & orchestration
```

## Troubleshooting

### Authentication Errors

**Issue:** `Authentication failed: Invalid username or password`

**Solution:**
- Verify credentials in `.env` file
- Ensure user has API Access permission
- Check if account is locked or expired

---

**Issue:** `401 Unauthorized` during export

**Solution:**
- Session expired - the tool auto-refreshes, but check logs
- Verify user still has required permissions

### Query Errors

**Issue:** `Studies not found in Vault`

**Solution:**
- Check study names in `config/config.yaml`
- Study names are case-sensitive
- Use exact names as they appear in Vault

---

**Issue:** `No documents found matching criteria`

**Solution:**
- Verify `document_status` filter in config
- Check if studies actually contain documents
- Run with `--dry-run` to see query details

### Download Errors

**Issue:** `Permission denied` for specific documents

**Solution:**
- User must have "Download Source" permission for document's current lifecycle state
- Some documents may be in restricted states (e.g., "Archived")
- Check user's Security Profile and Lifecycle Roles

---

**Issue:** Downloads are slow

**Solution:**
- Increase `download_threads` (max 10)
- Check network bandwidth
- Some files may be very large

---

**Issue:** `Connection reset` errors

**Solution:**
- Resume capability will retry automatically
- Check network stability
- Very large files (>1GB) may timeout - split into smaller batches

### Resume Issues

**Issue:** Export restarts from beginning

**Solution:**
- Check if `.logs/.resume_state.json` exists
- Don't use `--fresh` flag unless you want to restart
- Verify `resume_state_file` path in config

## Performance

### Expected Throughput

- **Query Rate:** ~1,000-10,000 docs/second (pagination)
- **Job Submission:** ~10,000 docs per batch
- **Job Processing:** 5-30 minutes per batch (server-side)
- **Download Rate:** 10 files concurrently, ~1-10 MB/s per thread

### Large Exports

For 50,000 documents:
- **Query Phase:** 1-2 minutes
- **Extraction Phase:** 30-60 minutes (5 batches × 10 min avg)
- **Transfer Phase:** 1-4 hours (depends on file sizes)
- **Total:** 2-5 hours

Use resume capability to handle interruptions during long exports.

## Security

### Credential Management

- **Never commit `.env`** to version control
- Use integration user (not personal account)
- Rotate passwords regularly
- Limit permissions to minimum required

### Audit Compliance

- All API calls are logged in Vault's audit trail
- User must have appropriate security profile
- Downloads are tracked per 21 CFR Part 11 requirements

## License

Proprietary - WiseTMF Internal Use Only

## Support

For issues or questions:
1. Check error log: `logs/errors.log`
2. Review Veeva Vault API documentation
3. Contact WiseTMF development team

---

**Version:** 1.0.0
**Last Updated:** 2026-02-05
