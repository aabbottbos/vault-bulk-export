# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository. It is designed to be **stable** - specific file counts and lists are maintained in `docs/` and referenced here.

## Project Overview

WiseTMF (Wise eTrial Master File) is a clinical trial document management platform for document scanning, AI-powered classification, review workflows, and 21 CFR Part 11 compliant audit trails.

**Tech Stack:** Laravel 10.x (PHP 8.2) backend, React 18 + TypeScript 5.2 + Vite 5.0 frontend, PostgreSQL 17 (only - SQLite not supported), DigitalOcean Spaces/MinIO for storage, Tailwind CSS 3.3.5.

## Documentation System

This repository uses a **tiered documentation approach**:

| Tier | Location | Update Frequency | Purpose |
|------|----------|------------------|---------|
| 1 | `CLAUDE.md` (this file) | Rarely (architecture changes) | Stable navigation guide |
| 2 | `docs/*.md` | Every feature branch | Living documentation |
| 3 | Code comments | With code changes | Inline context |

### Where to Find Information

| When you need to... | Look in... |
|---------------------|------------|
| Navigate all documentation | `docs/INDEX.md` |
| Understand architecture | `docs/architecture/OVERVIEW.md` |
| Find API endpoints | `docs/architecture/api/INDEX.md` |
| Understand database schema | `docs/architecture/database/INDEX.md` |
| Find a service | `docs/architecture/services/INDEX.md` |
| Find a React component | `docs/architecture/components/INDEX.md` |
| Understand a feature | `docs/features/INDEX.md` |
| Set up locally | `docs/operations/LOCAL_SETUP.md` |
| Onboard as new developer | `docs/guides/NEW_DEVELOPER.md` |
| Check code standards | `docs/CODE_STANDARDS.md` |

## Build/Test/Lint Commands

### Frontend (from `frontend/` directory)
```bash
npm run dev          # Start dev server (port 3000)
npm run build        # Production build (tsc + vite build)
npm run preview      # Preview production build
```

### Backend (from `api/` directory)
```bash
php artisan migrate              # Run migrations
php artisan db:seed              # Seed database
php artisan migrate:fresh --seed # Reset and seed
./vendor/bin/phpunit             # Run all tests
./vendor/bin/phpunit --testdox   # Run tests with names
./vendor/bin/phpunit tests/Feature/SomeTest.php  # Run single test file
./vendor/bin/phpunit --filter testMethodName     # Run single test method
```

### Docker (local development)
```bash
docker-compose up -d             # Start all services
docker-compose down              # Stop all services
docker-compose exec api php artisan migrate
docker-compose exec api ./vendor/bin/phpunit
```

## Architecture Patterns

### Request Flow
```
Request → Form Request Validation → Controller → Service → Model → Database → JSON Response
```

### Key Patterns

| Pattern | Description | Example Location |
|---------|-------------|------------------|
| Thin Controllers | HTTP handling only, delegate to services | `app/Http/Controllers/` |
| Service Layer | Business logic isolated from HTTP | `app/Services/` |
| Form Requests | Validation rules in dedicated classes | `app/Http/Requests/` |
| Registry Pattern | Dynamic provider resolution | `StorageProviderRegistry`, `ScanProcessorRegistry` |
| Interface Contracts | Plugin-style implementations | `app/Contracts/` |
| Trait Composition | Shared controller behaviors | `app/Http/Controllers/Traits/` |

### Entry Points
- Frontend: `frontend/src/main.tsx` → `App.tsx` (routes)
- Backend: `api/routes/api.php` (API routes)
- Auth: `api/app/Services/AuthService.php` + `frontend/src/contexts/AuthContext.tsx`

## Code Standards

**File size limits:** Controllers ≤400 lines, Services ≤300 lines, React Components ≤250 lines

For complete standards, see `docs/CODE_STANDARDS.md` and `docs/standards/`.

### Critical Rules (Never Violate)

| Rule | Reason |
|------|--------|
| PostgreSQL only | Compliance features, no SQLite support |
| Parameterized queries always | SQL injection prevention |
| Audit logging on significant actions | 21 CFR Part 11 compliance |
| Form Request validation | Consistent input validation |
| TypeScript strict mode | Type safety |

### Backend Conventions
- Use Form Request classes for validation
- All responses use JSON with explicit status codes
- SessionTokenGuard for authentication
- Audit logging via `AuditLogTrait`

### Frontend Conventions
- API calls go through `src/api/` modules (never call fetch directly)
- Use existing UI components from `src/components/ui/`
- New pages go in `src/pages/` with lazy loading for authenticated routes

## Common Tasks

### Adding a new API endpoint
1. Add route in `api/routes/api.php`
2. Create/update controller in `api/app/Http/Controllers/`
3. Create Form Request in `api/app/Http/Requests/` if validation needed
4. Create/update service in `api/app/Services/` for business logic
5. Update documentation in `docs/architecture/api/`
6. Add tests in `api/tests/Feature/`

### Adding a new service
1. Create service in `api/app/Services/`
2. If using DI, register in appropriate ServiceProvider
3. Document in `docs/architecture/services/`

### Adding a new React component
1. Shared UI → `frontend/src/components/ui/`
2. Feature-specific → `frontend/src/pages/[Feature]/components/`
3. Document in `docs/architecture/components/`

### Adding a new storage/processor provider
1. Implement interface from `api/app/Contracts/`
2. Register in appropriate Registry
3. Document in `docs/architecture/storage/` or `docs/architecture/processors/`

## Documentation Update Requirements

When your PR includes changes to:

| Change Type | Update These Docs |
|-------------|-------------------|
| New/modified API endpoint | `docs/architecture/api/` |
| New/modified service | `docs/architecture/services/` |
| New/modified component | `docs/architecture/components/` |
| Database schema changes | `docs/architecture/database/` |
| New middleware | `docs/architecture/middleware/` |
| New feature | `docs/features/` |

CI will warn (not fail) if documentation appears to be missing for new files.

## CI/CD Pipeline

GitLab CI stages: lint → test → validate-docs → build → deploy

| Stage | Job | Purpose |
|-------|-----|---------|
| lint | `php-lint` | PHP syntax check |
| lint | `typescript-check` | `tsc --noEmit` |
| test | `backend-test` | PHPUnit with PostgreSQL |
| validate-docs | `doc-check` | Warn on potential doc drift |
| build | `frontend-build` | Vite production build |

Environments: dev (auto on `dev` branch) → staging (auto on `master`) → production (manual)

## Compliance Context

FDA 21 CFR Part 11 and ICH E6(R3) compliant. TMF Zone document classification system. All user actions require audit trails.

For compliance details, see `docs/compliance/`.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Database connection fails | Check PostgreSQL is running: `docker-compose ps` |
| Frontend can't reach API | Verify API at `http://localhost:8080/health` |
| Tests fail locally | Ensure test DB exists: `docker-compose exec api php artisan migrate --env=testing` |
| Type errors | Run `npm run build` in frontend/ to see all errors |

For more troubleshooting, see `docs/operations/TROUBLESHOOTING.md`.

