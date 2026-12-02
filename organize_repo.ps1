# Run from the folder that contains all your files (flat). Creates the required layout.
# Review with:  powershell -ExecutionPolicy Bypass -File organize_repo.ps1
$dirs = "backend","backend\data","frontend","evaluation","docs","docs\screenshots"
foreach ($d in $dirs) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

$backend  = "auth.py","chat.py","db.py","desk.py","gmail_tool.py","graph.py","harness.py","manage.py",
            "privacy.py","redaction.py","tools.py","tracing.py","verify.py","schema.sql","privacy_notice.md"
$frontend = "app.py","order_app.py"
$eval     = "eval.py","report.py","eval_questions.json"

foreach ($f in $backend)  { if (Test-Path $f) { Move-Item $f "backend\"    } else { Write-Warning "missing: $f" } }
foreach ($f in $frontend) { if (Test-Path $f) { Move-Item $f "frontend\"   } else { Write-Warning "missing: $f" } }
foreach ($f in $eval)     { if (Test-Path $f) { Move-Item $f "evaluation\" } else { Write-Warning "missing: $f" } }
foreach ($f in "knowledge_base.md","orders.json","sample_tickets.json") {
  if (Test-Path "data\$f") { Move-Item "data\$f" "backend\data\" }
}
Remove-Item -Recurse -Force "data","__pycache__" -ErrorAction SilentlyContinue
Remove-Item "requirement.txt" -ErrorAction SilentlyContinue   # replaced by requirements.txt
Write-Host "Done. Now edit the paths listed in the guide (db.py, tracing.py, app.py, order_app.py)."
