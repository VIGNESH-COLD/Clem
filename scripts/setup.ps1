$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

function Assert-Exit([string]$step) {
    if ($LASTEXITCODE -ne 0) { throw "$step failed (exit $LASTEXITCODE)." }
}

py -3.11 --version
Assert-Exit 'Python 3.11 check (install Python 3.11 if missing)'
git --version
Assert-Exit 'Git check'
ollama list
Assert-Exit 'Ollama check (start Ollama first)'
py -3.11 -m venv .venv
Assert-Exit 'Virtual environment creation'
$python = Join-Path $root '.venv\Scripts\python.exe'
& $python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
Assert-Exit 'CPU PyTorch installation'
& $python -m pip install -r requirements.txt
Assert-Exit 'Dependencies installation'
ollama pull qwen2.5:7b
Assert-Exit 'Reasoning model download'
ollama pull nomic-embed-text
Assert-Exit 'Embedding model download'
$models = Join-Path $root 'models'
New-Item -ItemType Directory -Force -Path $models | Out-Null
$base = 'https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium'
foreach ($name in @('en_US-lessac-medium.onnx','en_US-lessac-medium.onnx.json')) {
    $target = Join-Path $models $name
    if (-not (Test-Path -LiteralPath $target)) {
        Invoke-WebRequest -UseBasicParsing -Uri "$base/$name" -OutFile "$target.partial"
        Move-Item -LiteralPath "$target.partial" -Destination $target
    }
}
& $python -c 'import assistant.config; print("Configuration import OK")'
Assert-Exit 'Configuration import'
& $python -m pytest -q
Assert-Exit 'Tests'
ollama list
Assert-Exit 'Model listing'
