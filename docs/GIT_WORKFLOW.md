# Professional Git Workflow

## Branching model
* `main` – always deployable; **protected** (no direct pushes, PR + 1 approval + green CI required).
* Feature branches off `main`: `feature/<module>-<short-desc>`, e.g. `feature/auth-jwt-rbac`, `feature/bookings-idempotency`,
  `fix/<…>`, `docs/<…>`, `test/<…>`.
* Small PRs (< ~400 changed lines), squash-merge or rebase-merge to keep history linear.

## Commit messages (Conventional Commits)
`feat(bookings): add idempotency-key replay`, `fix(auth): map DB errors to 503`, `test(concurrency): add quota race`,
`docs: add CAP/PACELC section`, `chore(docker): add healthchecks`.

## Module ownership (each member owns endpoints + tests for their module)
| Member | Module | Files |
|---|---|---|
| Member 1 | Auth, users, RBAC, security | `routers/auth.py`, `services/users.py`, `security.py`, `deps.py`, `tests/integration/test_auth.py` |
| Member 2 | Resources, buildings, cache, object storage | `routers/resources.py`, `services/resources.py`, `cache.py`, `storage.py`, `tests/integration/test_resources.py`, `test_files_and_health.py` |
| Member 3 | Bookings, idempotency, concurrency | `routers/bookings.py`, `services/bookings.py`, `services/idempotency.py`, `domain/`, `tests/concurrency/` |
| Member 4 | Infra, migrations, CI, docs, chaos tests | `Dockerfile`, `docker-compose.yml`, `nginx/`, `migrations/`, `tests/e2e/`, `docs/`, `README.md` |

(Replace with your real names; adapt if your team is smaller/larger – every member must own endpoints.)

## Review rules
1. Every PR is reviewed by a **teammate who did not write it** (use GitHub "Request review"; the template is in `.github/pull_request_template.md`).
2. Reviewer checks: tests added, concurrency/idempotency impact considered, migrations reversible, docs updated.
3. Author resolves all comments, then merges; delete the branch afterwards.

## Keeping the history balanced
Check contribution balance before submission:
```bash
git shortlog -sn --no-merges          # commits per author
```
Aim for each member to have a similar number of meaningful commits and at least 2-3 reviewed, merged PRs.

## Suggested PR sequence
1. `chore/project-skeleton` (compose, Dockerfile, CI) → 2. `feature/schema-migrations` → 3. `feature/auth-rbac` →
4. `feature/resources-listing-cache` → 5. `feature/resource-files-minio` → 6. `feature/bookings-core` →
7. `feature/idempotency` → 8. `test/concurrency-fault-injection` → 9. `test/e2e-chaos` → 10. `docs/architecture-readme`.
