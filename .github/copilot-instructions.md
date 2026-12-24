# Project Instructions

- Keep the client in `client/` and the API in `server/`; do not introduce a second application root.
- Use TypeScript strict mode and the existing Vite/React conventions for client changes.
- Use async APIs in FastAPI handlers. Do not block the event loop with synchronous database, HTTP, or sleep calls.
- Keep configuration in environment variables, validate it through `pydantic-settings`, and never commit secrets.
- Add or update focused tests for behavior changes. Run the relevant client or server checks before finishing.
- Keep WebSocket fan-out and simulation ownership explicit. The in-memory hub is single-process only; distributed deployments need Redis pub/sub and a single simulator leader.