# Phase 1: run locally (Windows PowerShell)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
pytest -q                      # 15 tests, no cloud calls
python -m scripts.run_local "Private Cloud Run service with a Cloud SQL Postgres, in asia-south1"
adk web agents                 # optional dev UI
```
Output Terraform lands in `output/<run_id>/` (git-ignored). Phase 1 never applies anything.
