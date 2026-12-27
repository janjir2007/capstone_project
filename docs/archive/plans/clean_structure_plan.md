# Clean folder structure (2026-12-27)

**Goal:** a repo front page with few folders, split like our other projects (backend / frontend), with no change in app behavior.

**Approaches:** (a) tidy only the root, docs and scripts, keep `src/`: safest, but still one mixed `src/`.
(b) split into `backend/`, `frontend/`, `ml/`, `deploy/`: **chosen**. Cost: imports change and the server units need a refresh.

| Old | New |
|---|---|
| `src/api`, `src/artlab`, `src/common` | `backend/api`, `backend/artlab`, `backend/common` |
| `src/data/*.sql`, `src/data/migrations`, `src/data/seed_demo.py`, `scripts/migrate.py`, `scripts/wipe_demo.py` | `backend/database/` |
| `src/data/*.py` (other) | `ml/data_prep/` |
| `src/ml`, `src/cv` | `ml/training`, `ml/vision` |
| `src/ui` | `frontend/` |
| `configs/`, `notebooks/`, `docs/labeling/` | `ml/configs/`, `ml/notebooks/`, `ml/labeling/` |
| `scripts/*.sh`, `scripts/*.awk`, `deploy/artlab_probe.sh` | `deploy/scripts/` |
| `scripts/` operator commands / ML tools / CI check | `backend/tools/` / `ml/tools/` / `tests/ci_check_pytest.py` |
| `requirements-api.txt`, `requirements-ui.txt`, `Dockerfile` | `backend/requirements.txt`, `frontend/requirements.txt`, `backend/Dockerfile` |
| `docs/*` | main docs stay; `docs/guides/`, `docs/reports/` (with `figures/`), `docs/archive/` |

`data/` and `models/` keep their place on each machine but are no longer in git (they held only `.gitkeep`).
`backend` uses `ml/vision/plate_reader.py` and `ml/data_prep/generator.py`, so the API image contains both folders.

**Server switch:** `docs/deploy.md` §15.
