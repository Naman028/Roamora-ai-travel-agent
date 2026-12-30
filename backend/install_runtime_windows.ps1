param(
    [ValidateSet("api", "inference")][string]$Runtime = "api",
    [string]$Python = "python"
)
$ErrorActionPreference = "Stop"
$BackendRoot = $PSScriptRoot
$RuntimeRoot = Join-Path $BackendRoot "artifacts\runtime-$Runtime\.venv"
$RuntimePython = Join-Path $RuntimeRoot "Scripts\python.exe"
$Version = & $Python -c "import platform, sys; print(platform.python_version() + ':' + sys.platform + ':' + platform.machine())"
if ($LASTEXITCODE -ne 0 -or $Version -ne "3.13.2:win32:AMD64") {
    throw "These locks require Windows x64 and CPython 3.13.2. Other platforms need their own validated lock."
}
if (-not (Test-Path -LiteralPath $RuntimePython)) {
    & $Python -m venv $RuntimeRoot
    if ($LASTEXITCODE -ne 0) { throw "Runtime environment creation failed." }
}
& $RuntimePython -m pip install "pip==26.2.1"
if ($LASTEXITCODE -ne 0) { throw "Pinned installer installation failed." }
if ($Runtime -eq "inference") {
    # Only Torch uses this index. Keep all other packages on the normal index.
    & $RuntimePython -m pip install --no-deps --index-url https://download.pytorch.org/whl/cu126 "torch==2.13.0+cu126"
    if ($LASTEXITCODE -ne 0) { throw "Pinned CUDA Torch installation failed." }
}
$LockFile = Join-Path $BackendRoot "runtime\$Runtime-windows-py313.lock.txt"
& $RuntimePython -m pip install -r $LockFile
if ($LASTEXITCODE -ne 0) { throw "Locked runtime installation failed." }
& $RuntimePython -m pip check
if ($LASTEXITCODE -ne 0) { throw "Runtime dependencies are inconsistent." }
Write-Host "Runtime Python: $RuntimePython"
Write-Host "Use one Uvicorn worker."
