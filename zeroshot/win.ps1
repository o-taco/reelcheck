# Windows launcher for the zero-shot method. Runs any script here with the venv's Python and
# keeps the ~6 GB of downloaded models on D: (in the gitignored models/ folder), not on C:.
#
#   .\win.ps1 check_models.py
#   .\win.ps1 serve.py                      then open http://localhost:7860
#   .\win.ps1 classify.py ..\reels --out out\reels
#
# First time only:
#   py -3.12 -m venv .venv
#   .\.venv\Scripts\python -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu128
#   .\.venv\Scripts\python -m pip install -r requirements.txt hf_xet fastapi uvicorn httpx python-multipart

$models = Join-Path $PSScriptRoot "..\models"
$env:HF_HOME = Join-Path $models "hf"
$env:TORCH_HOME = Join-Path $models "torch"
$env:MODELSCOPE_CACHE = Join-Path $models "modelscope"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
$env:PYTHONUTF8 = "1"                  # Windows' console otherwise crashes on non-English text
& (Join-Path $PSScriptRoot ".venv\Scripts\python.exe") @args
