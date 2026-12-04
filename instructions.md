# How to test the project

## Step 0: Prerequisites
- Docker with Compose v2: `docker compose version`
- Your `minio.license` file from the lab
- Free ports 8080, 9000 and 9001

## Step 1: Start the stack
```bash
unzip campus-booking.zip && cd campus-booking
cp /path/to/minio.license ./minio.license
docker compose up --build -d
```
Wait 30–60 seconds, then run:
```bash
docker compose ps
```
**Expected:**
- `postgres`, `redis`, `minio`, 3× `app` and `nginx` are running or healthy.
- `migrate` shows `Exited (0)`, which is correct because it is a one-shot job.

## Step 2: Health check
```bash
curl http://localhost:8080/health/ready
```
**Expected:** `{"status":"ok", ... "database":true,"redis":true,"object_storage":true}`

If `object_storage` is false, check `docker compose logs minio` (usually a license problem). The API still works.

## Step 3: Manual API test (Swagger)
1. Open http://localhost:8080/docs and click **Authorize**. Log in as `student@campus.kz` with password `Student12345`.
2. Run `GET /api/v1/resources` and copy one `id`.
3. Run `POST /api/v1/bookings` with header `Idempotency-Key: test-key-0001` and this body, using a future date:
   ```json
   {"resource_id":"<id>","start_time":"2030-01-15T10:00:00+06:00","end_time":"2030-01-15T11:00:00+06:00"}
   ```
   **Expected:** `201`.
4. Send the exact same request again. **Expected:** the same booking `id` and response header `idempotent-replayed: true`.
5. Change the key to `test-key-0002` and keep the same time. **Expected:** `409 slot_taken`.
6. Test roles:
   - As the student, call `POST /api/v1/resources`. **Expected:** `403`.
   - Re-authorize as `admin@campus.kz` with password `Admin12345`. The same call now works.
   - As admin, call `GET /api/v1/bookings`. **Expected:** you see all bookings, while the student sees only their own.
7. Test file upload: as admin, `POST /api/v1/resources/{id}/files` with a PNG, then `GET …/files` and open the returned `url` in your browser. You can also see the object in the MinIO console at http://localhost:9001 (`minioadmin` / `minioadminpassword`).

## Step 4: Check load balancing
```bash
for i in 1 2 3 4 5 6; do curl -s -D- -o /dev/null http://localhost:8080/health | grep -i x-served-by; done
```
**Expected:** three different container ids, each appearing twice.

## Step 5: Automated tests (unit, integration, concurrency)
```bash
docker compose --profile test run --rm --build tests
```
**Expected:** `82 passed, 3 skipped`, and a coverage table ending at about 96%. The 3 skipped tests are the chaos tests, which Step 6 runs. This command creates its own `bookings_test` database and does not touch your demo data.

## Step 6: Fault-injection tests on the live stack
This needs Python 3.12 on the host and the stack from Step 1 still running.
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
E2E=1 pytest tests/e2e -v        # PowerShell: $env:E2E=1; pytest tests/e2e -v
```
**Expected:** 3 passed.
- A replica is killed under load: 18 bookings, no loss, no duplicates.
- Postgres is stopped: the API returns 503 quickly, then recovers.
- Redis is stopped: the API keeps serving.

## Step 7: Manual failure experiments (optional)
```bash
docker kill $(docker compose ps -q app | head -n1)
curl -i http://localhost:8080/health          # still 200 from another replica
docker compose up -d                          # restarts the dead replica

docker compose stop redis
curl -s http://localhost:8080/health/ready    # "degraded"

docker compose stop postgres
curl -i http://localhost:8080/health/ready    # 503
docker compose start redis postgres
```

## Step 8: Clean up
```bash
docker compose down        # stop
docker compose down -v     # stop and delete all data
```

**If something fails:** `docker compose logs migrate app nginx` usually shows the cause. The README troubleshooting table covers the common cases (missing license, busy ports, old Compose version).