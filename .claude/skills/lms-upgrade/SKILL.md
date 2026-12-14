---
name: lms-upgrade
description: Check upstream frappe/payments/lms v16 releases, build the pinned image, and deploy it to Dokploy.
disable-model-invocation: true
---

# LMS upgrade

Moves the production LMS stack to the newest upstream `v16.*` release of frappe, payments and lms. The image is **pinned**: `deploy/versions.json` names an exact tag per app, and each build gets an immutable image tag `f<frappe>-p<payments>-l<lms>`. Deploying means pointing Dokploy's `LMS_TAG` at that tag; `create-site` backs up the site, then migrates, before the app services start.

Files this skill drives:

- `deploy/versions.json`: the pin.
- `.github/workflows/build-lms-image.yml`: builds and pushes `ghcr.io/sirgcmhatorey/lms:<tag>`.
- `deploy/docker-compose.yml`: the stack, single source of truth for Dokploy's compose file.
- `deploy/dokploy.py`: Dokploy API client (`--help` lists commands). Reads `DOKPLOY_API_KEY` from the environment and `url`, `composeId`, `siteUrl` from `deploy/dokploy.json`.

## Steps

### 1. Preflight

Run from the repo root on `develop`: `git pull --ff-only`, `gh auth status`, `python deploy/dokploy.py current-tag`.

Done when the tree is clean and up to date, `gh` is logged in, and `current-tag` prints a tag. That tag is **PREV_TAG**: record it, rollback needs it. An empty output means the stack predates pinning and runs the mutable tag `16`: PREV_TAG is `16`.

### 2. Check upstream

For each repo, the newest `v16.*` tag:

```bash
for r in frappe payments lms; do
  echo "$r $(git ls-remote --tags --refs https://github.com/frappe/$r 'v16.*' | sed 's#.*refs/tags/##' | sort -V | tail -1)"
done
```

Done when you have a table of pinned versus latest for all three apps. If all three match and PREV_TAG already equals the pin's tag (`f<frappe>-p<payments>-l<lms>`), report "up to date" with the table and stop. If they match but PREV_TAG differs, production is behind its own pin: skip step 3 and continue at step 4.

### 3. Pin

Write the latest tags into `deploy/versions.json`. Commit `chore(deploy): pin frappe <v> payments <v> lms <v>` and push to `develop`. Give the user a compare link per changed app: `https://github.com/frappe/<app>/compare/<old>...<new>`.

Done when the commit is on `origin/develop`.

### 4. Build

```bash
gh workflow run build-lms-image.yml --ref develop
gh run list --workflow build-lms-image.yml --limit 1 --json databaseId,url
gh run watch <id> --exit-status --interval 30
```

Done when the run concludes `success`; the **NEW_TAG** is in the run summary (`LMS_TAG=...`) and equals `f<frappe>-p<payments>-l<lms>` from the pin. On failure, show the failed step's log (`gh run view <id> --log-failed`), leave the pin commit in place, and stop: nothing has touched production.

### 5. Confirm

Show the user PREV_TAG, NEW_TAG and the compare links, and ask for approval to deploy to production. Proceed only on an explicit yes.

### 6. Deploy

```bash
python deploy/dokploy.py push-compose
python deploy/dokploy.py set-tag <NEW_TAG>
python deploy/dokploy.py deploy "LMS <NEW_TAG>"
python deploy/dokploy.py wait
```

Done when `wait` prints `done`. On `error` or timeout, go to rollback.

### 7. Smoke test

Wait for `create-site` to finish (migrate can take minutes), then with `siteUrl` from `deploy/dokploy.json`:

```bash
curl -fsS <siteUrl>/api/method/ping          # {"message":"pong"}
curl -fsS -o /dev/null -w '%{http_code}\n' <siteUrl>/lms   # 200
```

Retry for up to 10 minutes while the services start. Done when both pass: report PREV_TAG, NEW_TAG and the versions deployed. If they still fail, go to rollback.

## Rollback

```bash
python deploy/dokploy.py set-tag <PREV_TAG>
python deploy/dokploy.py deploy "Rollback to <PREV_TAG>"
python deploy/dokploy.py wait
```

Then rerun the smoke test and report to the user both the failure and the rollback result. Tell them the database was already migrated by the new version: if the old code misbehaves on it, restore the backup `create-site` took before migrating (`sites/<site>/private/backups/` in the `sites` volume, newest set) with `bench --site <site> restore <db.sql.gz> --with-public-files <...> --with-private-files <...>` inside the `backend` container. Restoring is the user's call: it rolls the data back to the backup.

## Reference

- **Major versions**: the skill only follows `v16.*`. A move to v17 changes `FRAPPE_BRANCH` compatibility, `required_apps` and possibly the compose; treat it as a manual upgrade.
- **Why pin**: Dokploy runs `docker compose up`, which pulls only missing images. A reused tag never reaches the server; a new tag always does, and the old tag stays available for rollback.
- **Why the upstream image is not used**: `ghcr.io/frappe/lms` ships frappe only, because its workflow passes `APPS_JSON_BASE64` as a build-arg while `frappe_docker` reads `apps.json` from a BuildKit secret.
- **GHCR visibility**: the package `lms` must stay public, or Dokploy's pull fails with `denied`.
