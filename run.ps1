param(
    [ValidateSet('serve', 'train', 'test', 'admin')]
    [string]$Mode = 'serve',
    [string]$Username = 'admin',
    [string]$Python
)

$ErrorActionPreference = 'Stop'

if (-not $Python) {
    $venvPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $codexPython = 'C:\Program Files\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1123-915-0_26.1123.915.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        $Python = $venvPython
    } elseif ((Test-Path -LiteralPath $codexPython) -and
              (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.deps\flask'))) {
        $Python = $codexPython
        $devPackages = Join-Path $PSScriptRoot '.deps'
    } else {
        $Python = 'python'
    }
}

$oldImportPath = $env:PYTHONPATH
Push-Location $PSScriptRoot
try {
    if ($devPackages) {
        $env:PYTHONPATH = $devPackages
    }
    switch ($Mode) {
        'serve' { & $Python app.py }
        'train' { & $Python train.py }
        'test' { & $Python -m unittest -v }
        'admin' { & $Python -m flask --app app:create_app create-admin $Username }
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Python exited with code $LASTEXITCODE."
    }
} finally {
    $env:PYTHONPATH = $oldImportPath
    Pop-Location
}
