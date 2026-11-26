# Local development launcher (Windows PowerShell).
#   .\run.ps1            -> install deps if needed, migrate, seed demo data, start on http://127.0.0.1:8000
#   .\run.ps1 -Test      -> run the automated test suite
param([switch]$Test, [int]$Port = 8000)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  python -m venv (Join-Path $root ".venv")
  & $py -m pip install --upgrade pip
  & $py -m pip install -r (Join-Path $root "backend\requirements.txt")
}
Push-Location (Join-Path $root "backend")
try {
  if ($Test) { & $py -m pytest -q; return }
  & $py -m app.cli init-db
  & $py -m app.cli seed
  Write-Host "Demo credentials (local only): $root\instance\DEMO_CREDENTIALS.txt"
  & $py -m uvicorn app.main:app --host 127.0.0.1 --port $Port
} finally { Pop-Location }
