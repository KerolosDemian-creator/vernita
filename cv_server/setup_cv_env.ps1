# Creates .venv312 and installs the Python CV prototype dependencies.
# Usage:  powershell -ExecutionPolicy Bypass -File .\setup_cv_env.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$venv = Join-Path $root ".venv312"
$python = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $python)) {
    Write-Host "Creating Python 3.12 virtual environment..."
    py -3.12 -m venv $venv
}
if (-not (Test-Path $python)) {
    throw "Python 3.12 venv could not be created. Install Python 3.12 first (py -3.12 --version)."
}

Write-Host "Upgrading pip..."
& $python -m pip install --upgrade pip

Write-Host "Installing CPU PyTorch (used by HSEmotion)..."
& $python -m pip install torch==2.5.1 torchvision==0.20.1 --index-url https://download.pytorch.org/whl/cpu

Write-Host "Installing MediaPipe / OpenCV / websockets..."
& $python -m pip install -r (Join-Path $root "requirements-cv.txt")

Write-Host "Installing HSEmotion..."
& $python -m pip install -r (Join-Path $root "requirements-emotion.txt")

Write-Host ""
Write-Host "Done. Start the server with:"
Write-Host "  .\.venv312\Scripts\python.exe cv_server.py"
