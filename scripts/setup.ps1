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
$llmModel = & $python -c 'from assistant.config import load_config; print(load_config().llm.model)'
Assert-Exit 'Configured reasoning model lookup'
ollama pull $llmModel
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
& $python -c 'from assistant.config import load_config; from faster_whisper import WhisperModel; c=load_config(); WhisperModel(c.stt.model, device="cpu", compute_type="int8", cpu_threads=c.stt.cpu_threads); print("Speech recognition model ready")'
Assert-Exit 'Speech recognition model setup'
& $python -c 'from assistant.config import load_config; from assistant.security.policy import Policy; print("Available apps:", ", ".join(sorted(Policy(load_config()).apps)))'
Assert-Exit 'Supported application detection'
& $python -m pytest -q
Assert-Exit 'Tests'
ollama list
Assert-Exit 'Model listing'
