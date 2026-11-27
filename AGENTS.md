# Repository Guidelines

## Project Structure & Module Organization

`
Vibe-Trading v2/
├── backend/                 # Python FastAPI trading engine
│   ├── agents/             # Trading agents (orchestrator, risk, strategy, etc.)
│   ├── api/                # FastAPI routes & endpoints
│   ├── app/                # Core application setup
│   ├── adapters/           # Broker adapters (cTrader, Alpaca)
│   ├── domain/             # Domain models & entities
│   ├── services/           # Business logic services
│   ├── strategies/         # Trading strategy implementations
│   ├── storage/            # Persistence (SQLite, Google Drive)
│   ├── security/           # Authentication & encryption
│   ├── data/               # Market data fetching
│   └── tests/              # Extensive pytest test suite
├── frontend/               # React + TypeScript + Vite
│   ├── src/                # React components & hooks
│   ├── tests/              # Node.js test files
│   └── dist/               # Production build output
├── scripts/                # Utility scripts
├── docs/                   # Documentation
├── strategy-backtest/      # Backtesting utilities
└── openspec/               # OpenAPI specifications
`

## Build, Test, and Development Commands

### Backend (Python)
| Command | Description |
|---------|-------------|
| pip install -e ".[dev]" | Install with dev dependencies |
| pip install -e ".[broker]" | Install with broker adapters |
| pip install -e ".[research]" | Install research/backtesting deps |
| pytest | Run all backend tests |
| pytest -k "test_name" | Run specific test |
| ruff check . | Lint with Ruff |
| python -m backend.app | Run backend locally |

### Frontend (Node.js)
| Command | Description |
|---------|-------------|
| npm install | Install dependencies |
| npm run dev | Start Vite dev server |
| npm run build | Type-check + production build |
| npm run lint | ESLint check |
| npm run test:* | Run specific test suites (journal, signals, chart, etc.) |

### Full Stack
| Command | Description |
|---------|-------------|
| docker-compose up | Run full stack with containers |
| ./start-local.cmd | Start both backend & frontend (Windows) |
| ./start.sh | Start both backend & frontend (Unix) |

## Coding Style & Naming Conventions

### Python (Backend)
- **Formatter/Linter**: Ruff (line-length: 120, target: py311)
- **Imports**: Standard library → third-party → local
- **Naming**: snake_case for functions/variables, PascalCase for classes
- **Type hints**: Required for public APIs, encouraged everywhere
- **Async**: Use async/await for I/O operations

### TypeScript (Frontend)
- **Linter**: ESLint with React hooks & refresh plugins
- **Type checking**: tsc -b in build pipeline
- **Naming**: camelCase for variables/functions, PascalCase for components
- **Imports**: Grouped with blank lines (external → internal → relative)

## Testing Guidelines

### Backend
- **Framework**: pytest with conftest.py fixtures
- **Location**: backend/tests/ (100+ test files)
- **Naming**: test_<module>_<feature>.py or test_<feature>.py
- **Coverage**: Run pytest --cov=backend for coverage
- **Patterns**: Extensive use of fixtures, parametrize, and async tests

### Frontend
- **Framework**: Node.js native test runner (--experimental-strip-types)
- **Location**: frontend/tests/
- **Naming**: <feature>.test.ts
- **Run**: npm run test:<suite> (journal, signals, chart, studio-ui, etc.)

## Commit & Pull Request Guidelines

### Commit Messages
Follow conventional commits inferred from git history:
- feat: add new risk gate for position sizing
- fix: resolve cTrader reconnection race condition
- test: add acceptance tests for strategy lifecycle
- refactor: simplify broker adapter interface
- docs: update API endpoint documentation

### Pull Requests
- **Description**: Clear summary of changes + motivation
- **Linked Issues**: Reference related GitHub issues
- **Tests**: All tests must pass; add tests for new features
- **Linting**: ruff check . and npm run lint must pass
- **Screenshots**: Required for UI changes

## Security & Configuration Tips

- **Secrets**: Never commit .env files; use .env.example as template
- **Credentials**: Windows Credential Manager for cTrader tokens (see test_windows_credentials.py)
- **OAuth**: cTrader OAuth flow implemented in backend/security/
- **Environment**: Copy .env.example → .env and configure before running

## Architecture Overview

- **Event-driven**: Agents communicate via async message passing
- **Strategy Pipeline**: Signal → Confluence → Risk Gate → Execution
- **Broker Abstraction**: Unified interface for cTrader/Alpaca/paper trading
- **Resilience**: Comprehensive fault injection tests (network, clock, DB, broker)
- **Observability**: Structured logging, journal comparison, reconciliation health checks
