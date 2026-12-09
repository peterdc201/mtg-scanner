# Run by MTG Card Scanner Setup.exe after it has copied the app into <InstallDir>\app.
# 1. finds Python 3.12+ with tkinter on this PC, or installs Python 3.12 from python.org
#    (only after checking the download is signed by the Python Software Foundation);
# 2. makes a private Python environment in <InstallDir>\env and installs the app's parts into it.
# Everything it does is written to <InstallDir>\install-log.txt as well as the Setup window.
# If it fails, the reason goes in <InstallDir>\install-error.txt, which Setup shows.
param([Parameter(Mandatory = $true)][string]$InstallDir)

# 'Continue': in Windows PowerShell 5 a program's warnings (pip prints some) would otherwise stop the script.
# Steps that must not fail say -ErrorAction Stop themselves.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'          # (the progress bar makes downloads very slow)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = '3.12.10'
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe"
$Log = Join-Path $InstallDir 'install-log.txt'
$ErrorFile = Join-Path $InstallDir 'install-error.txt'

function Say([string]$text) {
    Write-Output $text
    Add-Content -Path $Log -Value $text -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Note([string]$text) {
    # like Say, but safe inside functions that return a value (prints to the window, not the output)
    Write-Host $text
    Add-Content -Path $Log -Value $text -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Test-Python([string[]]$cmd) {
    # Python 3.12+ that has tkinter (the windows toolkit the app needs)? The app's parts (NumPy
    # in particular) need 3.12 or newer, so an older Python is left alone and 3.12 is installed.
    $exe, $rest = $cmd
    if ($exe -like '*\WindowsApps\*') { return $false }   # the Microsoft Store placeholder, not Python
    try {
        & $exe @rest -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Find-Python {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += , @('py', '-3.12'); $candidates += , @('py', '-3') }
    foreach ($v in '312', '313', '314') {
        foreach ($base in $env:LOCALAPPDATA, $env:ProgramFiles) {
            if (-not $base) { continue }
            foreach ($root in (Join-Path $base 'Programs\Python'), $base, (Join-Path $base 'Python')) {
                $p = Join-Path $root "Python$v\python.exe"
                if (Test-Path $p) { $candidates += , @($p) }
            }
        }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { $candidates += , @($onPath.Source) }
    foreach ($c in $candidates) {
        $ok = Test-Python $c
        Note "  Python check: $($c -join ' ') -> $(if ($ok) { 'usable' } else { 'not usable (needs 3.12+ with tkinter)' })"
        if (-not $ok) { continue }
        $exe, $rest = $c
        if (-not $rest -and $exe -like '*.exe' -and (Test-Path $exe)) { return $exe }
        # "py -3.12" etc.: ask Python where its python.exe is, so the environment doesn't depend on the
        # launcher. It writes the answer to a file (printed output can get lost when Setup runs this).
        $where = Join-Path $env:TEMP "mtg-scanner-python-path.txt"
        Remove-Item $where -Force -ErrorAction SilentlyContinue
        try {
            & $exe @rest -c "import sys; open(sys.argv[1], 'w', encoding='utf-8').write(sys.executable)" $where 2>$null | Out-Null
            $real = [string](Get-Content -Path $where -Raw -ErrorAction Stop)
        } catch { $real = '' }
        Remove-Item $where -Force -ErrorAction SilentlyContinue
        $real = $real.Trim()
        if ($real -and (Test-Path $real)) { return $real }
        Note "  (couldn't find where that Python is installed)"
    }
    return $null
}

try {
    Set-Content -Path $Log -Value "MTG Card Scanner setup, $(Get-Date)" -Encoding UTF8 -ErrorAction Stop
    Remove-Item $ErrorFile -Force -ErrorAction SilentlyContinue
    $python = Find-Python
    if ($python) {
        Say "Using the Python already on this PC: $python"
    } else {
        Say "No Python 3.12 or newer on this PC. Downloading Python $PythonVersion from python.org (any older Python is left as it is)..."
        $setup = Join-Path $env:TEMP "python-$PythonVersion-amd64.exe"
        try {
            Invoke-WebRequest -Uri $PythonUrl -OutFile $setup -UseBasicParsing -ErrorAction Stop
        } catch {
            throw "Couldn't download Python from python.org ($($_.Exception.Message)). Check the internet connection, or install Python 3.12 from python.org yourself, then run Setup again."
        }
        $sig = Get-AuthenticodeSignature -FilePath $setup -ErrorAction Stop
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike '*O=Python Software Foundation*') {
            Remove-Item $setup -Force -ErrorAction SilentlyContinue
            throw "The Python download isn't signed by the Python Software Foundation, so it wasn't run."
        }
        Say 'Download checked (signed by the Python Software Foundation). Installing Python (about a minute)...'
        $p = Start-Process -FilePath $setup -Wait -PassThru -ErrorAction Stop -ArgumentList @(
            '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_test=0', 'Include_launcher=1',
            'Include_tcltk=1', 'Include_pip=1', 'Shortcuts=0', 'AssociateFiles=0')
        Remove-Item $setup -Force -ErrorAction SilentlyContinue
        if ($p.ExitCode -ne 0) { throw "Python's installer stopped with code $($p.ExitCode)." }
        $python = Find-Python
        if (-not $python) { throw 'Python was installed but cannot be found. Restart the PC and run Setup again.' }
        Say "Python installed: $python"
    }

    $envDir = Join-Path $InstallDir 'env'
    $envPython = Join-Path $envDir 'Scripts\python.exe'
    if (-not (Test-Path $envPython) -or -not (Test-Python @($envPython))) {
        if (Test-Path $envDir) { Remove-Item $envDir -Recurse -Force -ErrorAction Stop }
        Say 'Making a private Python environment for the app...'
        & $python -m venv $envDir 2>&1 | ForEach-Object { Say "$_" }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $envPython)) { throw 'Could not make the Python environment.' }
    }

    Say 'Downloading the parts the app needs (OpenCV, NumPy, Pillow and more: about 100 MB)...'
    & $envPython -m pip install --disable-pip-version-check --no-input --upgrade pip 2>&1 | ForEach-Object { Say "$_" }
    $req = Join-Path $InstallDir 'app\requirements.txt'
    & $envPython -m pip install --disable-pip-version-check --no-input -r $req -c (Join-Path $InstallDir 'app\constraints.txt') 2>&1 |
        ForEach-Object { Say "$_" }
    if ($LASTEXITCODE -ne 0) {
        # the exact tested versions didn't fit this PC: let pip pick versions that do
        Say 'The tested versions could not be installed here. Trying the newest versions that fit this PC...'
        & $envPython -m pip install --disable-pip-version-check --no-input -r $req 2>&1 | ForEach-Object { Say "$_" }
        if ($LASTEXITCODE -ne 0) {
            throw "Downloading the app's parts (OpenCV, NumPy ...) failed. Check the internet connection, and that no firewall or antivirus is blocking Python, then run Setup again."
        }
    }

    & $envPython -c "import cv2, numpy, PIL, requests, customtkinter" 2>&1 | ForEach-Object { Say "$_" }
    if ($LASTEXITCODE -ne 0) { throw 'The parts were downloaded but the app cannot load them.' }
    Say 'All done.'
    exit 0
} catch {
    Say "SETUP FAILED: $($_.Exception.Message)"
    Set-Content -Path $ErrorFile -Value $_.Exception.Message -Encoding ASCII -ErrorAction SilentlyContinue
    exit 1
}
