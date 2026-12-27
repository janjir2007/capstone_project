# Oil Change Predictor — Geo-Expert LLC

A mobile web app for a real oil change service in Mongolia.
The oil changer photographs a truck, the app reads the plate,
and predicts when that truck needs its next oil change.

<img src="docs/reports/figures/slides/zoom/1_app_form.png" alt="App screenshot: plate recognized (demo data)" width="280">

## Key results
- Plate detection (YOLO): mAP50 0.99
- Next-change prediction: beats the fixed-interval baseline (MAE 12.3 vs 13.3 days)
- Live on a cloud server with HTTPS, daily tested backups, CI on every push

## Tech stack
Python · FastAPI · PostgreSQL · Streamlit · YOLO · XGBoost · SHAP · Docker

## Project structure
```
├── backend/
│   ├── api/         # FastAPI: main.py, routers/, messenger/, schemas.py, pace.py
│   ├── artlab/      # Artlab payment sync (read-only client)
│   ├── common/      # features.py (shared train + serve), plates.py (normalization)
│   ├── database/    # schema.sql, migrations/, migrate.py, seed_demo.py, wipe_demo.py
│   ├── tools/       # one-off operator commands
│   └── Dockerfile, requirements.txt
├── frontend/        # Streamlit UI: app.py, views/, Dockerfile, requirements.txt
├── ml/
│   ├── data_prep/   # synthetic generator, cleaning, visit dates
│   ├── training/    # baselines, train, tune, evaluate, explain
│   ├── vision/      # YOLO plate detection + character recognition
│   ├── configs/     # YAML settings
│   ├── tools/       # latency benchmark, slide figures
│   └── labeling/, notebooks/
├── deploy/          # Caddyfile, systemd/, scripts/ (backup, restore, wipe)
├── docs/            # main docs; guides/, reports/ (results + figures), archive/
└── tests/
```
Run it locally: `docker compose up -d --build`. More in [docs/](docs/): the
[API contract](docs/api_contract.md), [deploy guide](docs/deploy.md) and
[model results](docs/reports/ml_results.md).

## Honest note
The model is trained on synthetic data built from real service rules;
real records are used for validation as they come in.
