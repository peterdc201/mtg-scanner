# Run by MTG Card Scanner Setup.exe:
# Normally it downloads the ready-made program that GitHub built and tested (the newest
# "release" of the repository), checks its SHA-256 fingerprint, and puts it in <InstallDir>.
# No Python is needed then. Only if there's no release yet does it set the app up from its code:
# 1. downloads the newest version of the app from its GitHub repository into <InstallDir>\app
#    (the repository is private: it uses the read-only GitHub key typed into Setup, or the one
#    saved by an earlier install), and saves the key, encrypted, for the app's own updater;
# 2. finds Python 3.12+ with tkinter on this PC, or installs Python 3.12 from python.org
#    (only after checking the download is signed by the Python Software Foundation);
# 3. makes a private Python environment in <InstallDir>\env and installs the app's parts into it.
# Everything it does is written to <InstallDir>\install-log.txt as well as the Setup window.
# If it fails, the reason goes in <InstallDir>\install-error.txt, which Setup shows.
param([Parameter(Mandatory = $true)][string]$InstallDir,
      [string]$KeyFile = '',      # a file holding the GitHub key typed into Setup (Setup deletes it afterwards)
      [string]$Api = 'https://api.github.com')    # (only changed by the tests)

# 'Continue': in Windows PowerShell 5 a program's warnings (pip prints some) would otherwise stop the script.
# Steps that must not fail say -ErrorAction Stop themselves.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'          # (the progress bar makes downloads very slow)
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PythonVersion = '3.12.10'
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe"
$Repo = 'peterdc201/mtg-scanner'
$Branch = 'main'
$DataDir = Join-Path $HOME '.mtg_scanner'                    # where the app keeps its data (and the key)
$SavedKey = Join-Path $DataDir 'github_key.dat'
$OnWindows = -not ($PSVersionTable.PSEdition -eq 'Core' -and -not $IsWindows)
$ProgramName = 'MTG Card Scanner.exe'
$ProgramAsset = 'MTG-Card-Scanner.exe'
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

# ------------------------------------------------------------------ GitHub
function Test-Key([string]$key) { return $key -match '^(github_pat_|ghp_)[A-Za-z0-9_]{20,250}$' }

function Read-SavedKey {
    # the key an earlier install (or the app) saved: "dpapi:<base64>" (Windows-encrypted) or "plain:<base64>"
    try {
        $kind, $body = ([IO.File]::ReadAllText($SavedKey)).Split(':', 2)
        $raw = [Convert]::FromBase64String($body.Trim())
        if ($kind -eq 'dpapi') {
            Add-Type -AssemblyName System.Security
            $raw = [Security.Cryptography.ProtectedData]::Unprotect($raw, $null, 'CurrentUser')
        }
        return [Text.Encoding]::UTF8.GetString($raw)
    } catch { return '' }
}

function Save-Key([string]$key) {
    # the same format the app's updater reads (encrypted so only this Windows user can read it)
    New-Item -ItemType Directory -Path $DataDir -Force -ErrorAction Stop | Out-Null
    $raw = [Text.Encoding]::UTF8.GetBytes($key)
    $data = 'plain:' + [Convert]::ToBase64String($raw)
    if ($OnWindows) {
        try {
            Add-Type -AssemblyName System.Security
            $data = 'dpapi:' + [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect($raw, $null, 'CurrentUser'))
        } catch { }
    }
    [IO.File]::WriteAllText($SavedKey, $data)
}

function Get-GitHub([string]$path, [string]$key, [string]$outFile = '') {
    $headers = @{ Authorization = "Bearer $key"; Accept = 'application/vnd.github+json';
                  'X-GitHub-Api-Version' = '2022-11-28'; 'User-Agent' = 'mtg-scanner-setup' }
    try {
        if ($outFile) {
            Invoke-WebRequest -Uri "$Api$path" -Headers $headers -OutFile $outFile -UseBasicParsing -ErrorAction Stop
            return $null
        }
        return Invoke-RestMethod -Uri "$Api$path" -Headers $headers -UseBasicParsing -ErrorAction Stop
    } catch {
        $code = 0
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code -eq 401) { throw 'GitHub refused the key. It may have expired or been mistyped: make a new one and run Setup again.' }
        if ($code -eq 403 -or $code -eq 404) {
            throw "The key can't see $Repo. When you make it, choose that repository and give it Contents: Read-only."
        }
        throw "Couldn't reach GitHub ($($_.Exception.Message)). Check the internet connection and run Setup again."
    }
}

function Get-Asset([string]$id, [string]$key, [string]$outFile) {
    # GitHub answers a release file request by sending us on to its file server. That server must
    # not get the key (it refuses requests carrying two kinds of login), so follow it by hand.
    $req = [Net.HttpWebRequest]::Create("$Api/repos/$Repo/releases/assets/$id")
    $req.AllowAutoRedirect = $false
    $req.UserAgent = 'mtg-scanner-setup'
    $req.Accept = 'application/octet-stream'
    $req.Headers.Add('Authorization', "Bearer $key")
    $req.Headers.Add('X-GitHub-Api-Version', '2022-11-28')
    try { $resp = $req.GetResponse() } catch {
        throw "Couldn't download the app from GitHub ($($_.Exception.Message)). Check the internet connection and run Setup again."
    }
    try {
        $code = [int]$resp.StatusCode
        if ($code -ge 300 -and $code -lt 400) {
            $next = $resp.Headers['Location']
        } elseif ($code -eq 200) {
            $out = [IO.File]::Create($outFile)
            try { $resp.GetResponseStream().CopyTo($out) } finally { $out.Close() }
            return
        } else { throw "GitHub answered $code." }
    } finally { $resp.Close() }
    try {
        Invoke-WebRequest -Uri $next -OutFile $outFile -UseBasicParsing -Headers @{ 'User-Agent' = 'mtg-scanner-setup' } -ErrorAction Stop
    } catch {
        throw "Couldn't download the app ($($_.Exception.Message)). Check the internet connection and run Setup again."
    }
}

function Install-Program([string]$key) {
    # The ready-made program from the newest GitHub release. Returns $false if there's none yet.
    Say "Finding the newest version of the app on GitHub..."
    $headers = @{ Authorization = "Bearer $key"; Accept = 'application/vnd.github+json';
                  'X-GitHub-Api-Version' = '2022-11-28'; 'User-Agent' = 'mtg-scanner-setup' }
    try {
        $release = Invoke-RestMethod -Uri "$Api/repos/$Repo/releases/latest" -Headers $headers -UseBasicParsing -ErrorAction Stop
    } catch {
        $code = 0
        try { $code = [int]$_.Exception.Response.StatusCode } catch { }
        if ($code -eq 404) { Say 'No ready-made program on GitHub yet: setting the app up from its code instead.'; return $false }
        if ($code -eq 401) { throw 'GitHub refused the key. It may have expired or been mistyped: make a new one and run Setup again.' }
        if ($code -eq 403) { throw "The key can't see $Repo. When you make it, choose that repository and give it Contents: Read-only." }
        throw "Couldn't reach GitHub ($($_.Exception.Message)). Check the internet connection and run Setup again."
    }
    $program = $release.assets | Where-Object { $_.name -eq $ProgramAsset } | Select-Object -First 1
    $checksum = $release.assets | Where-Object { $_.name -eq "$ProgramAsset.sha256" } | Select-Object -First 1
    if (-not $program -or -not $checksum) { Say 'The newest release has no program in it: setting the app up from its code instead.'; return $false }
    $commit = ''
    foreach ($line in ([string]$release.body).Split("`n")) { if ($line -match '^Commit:\s*([0-9a-f]{40})') { $commit = $Matches[1] } }
    $change = ''
    foreach ($line in ([string]$release.body).Split("`n")) { if ($line -match '^Change:\s*(.+)$') { $change = $Matches[1].Trim() } }
    Say "Downloading version $(if ($commit) { $commit.Substring(0, 7) } else { $release.tag_name }): $change"

    $work = Join-Path $InstallDir 'download'
    if (Test-Path $work) { Remove-Item $work -Recurse -Force -ErrorAction Stop }
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    $sumFile = Join-Path $work 'program.sha256'
    $newFile = Join-Path $work 'program.exe'
    Get-Asset ([string]$checksum.id) $key $sumFile
    $expected = (([IO.File]::ReadAllText($sumFile)).Trim() -split '\s+')[0].ToLower()
    if ($expected -notmatch '^[0-9a-f]{64}$') { throw "The program's fingerprint is missing on GitHub. Nothing was installed." }
    Say "Downloading the program (about $([math]::Round($program.size / 1MB)) MB)..."
    Get-Asset ([string]$program.id) $key $newFile
    # (.NET directly: Get-FileHash is missing from some Windows PowerShell sessions)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($newFile)
    try { $actual = -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') }) }
    finally { $stream.Dispose(); $sha.Dispose() }
    if ($actual -ne $expected) { throw "The download doesn't match its fingerprint (it may have been damaged on the way). Nothing was installed: run Setup again." }
    $head = New-Object byte[] 2
    $fs = [IO.File]::OpenRead($newFile); try { [void]$fs.Read($head, 0, 2) } finally { $fs.Close() }
    if ([Text.Encoding]::ASCII.GetString($head) -ne 'MZ') { throw "The download isn't a Windows program. Nothing was installed." }
    Say 'Download checked (its fingerprint matches the one GitHub made when it built it).'

    $target = Join-Path $InstallDir $ProgramName
    try { Copy-Item -Path $newFile -Destination $target -Force -ErrorAction Stop } catch {
        throw 'Could not put the program in place. Close MTG Card Scanner if it is open, then run Setup again.'
    }
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
    # an earlier install that ran from the code: no longer needed (your collection lives elsewhere)
    foreach ($old in 'app', 'env') {
        $p = Join-Path $InstallDir $old
        if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue }
    }
    Say 'Program installed.'
    return $true
}

function Install-App([string]$key) {
    Say "Finding the newest version of the app on GitHub..."
    $commit = Get-GitHub "/repos/$Repo/commits/$Branch" $key
    $sha = [string]$commit.sha
    if ($sha -notmatch '^[0-9a-f]{40}$') { throw 'GitHub sent something unexpected. Run Setup again later.' }
    Say "Downloading version $($sha.Substring(0, 7)): $(([string]$commit.commit.message).Split("`n")[0])"
    $work = Join-Path $InstallDir 'download'
    if (Test-Path $work) { Remove-Item $work -Recurse -Force -ErrorAction Stop }
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    $zip = Join-Path $work 'app.zip'
    Get-GitHub "/repos/$Repo/zipball/$sha" $key $zip | Out-Null
    Expand-Archive -Path $zip -DestinationPath (Join-Path $work 'x') -Force -ErrorAction Stop
    $top = Get-ChildItem -Path (Join-Path $work 'x') -Directory | Select-Object -First 1
    if (-not $top -or -not (Test-Path (Join-Path $top.FullName 'run_scanner.py')) -or
        -not (Test-Path (Join-Path (Join-Path $top.FullName 'mtg_scanner') '__main__.py'))) {
        throw "The download doesn't look like the app. Nothing was installed."
    }
    # which version this is, for the app's updater
    Set-Content -Path (Join-Path (Join-Path $top.FullName 'mtg_scanner') 'build_info.py') -Encoding ASCII -ErrorAction Stop -Value @(
        '"""Which version of the code this is (filled in when it is packed or updated)."""',
        "COMMIT = `"$sha`"")
    $app = Join-Path $InstallDir 'app'
    if (Test-Path $app) { Remove-Item $app -Recurse -Force -ErrorAction Stop }   # old code only: your collection lives elsewhere
    Move-Item -Path $top.FullName -Destination $app -ErrorAction Stop
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
    Say 'App downloaded.'
}

# ------------------------------------------------------------------ Python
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

    # 1. the app itself, from GitHub
    $key = ''
    if ($KeyFile -and (Test-Path $KeyFile)) { $key = ([IO.File]::ReadAllText($KeyFile)).Trim() }
    $typed = [bool]$key
    if (-not $key) { $key = (Read-SavedKey).Trim() }
    if (-not $key) { throw 'Setup needs your GitHub key to download the app. Run Setup again and paste it in.' }
    if (-not (Test-Key $key)) { throw "That doesn't look like a GitHub key. It should start with github_pat_ or ghp_." }
    $ready = Install-Program $key
    if ($typed) {
        Save-Key $key
        Say 'GitHub key saved for the app''s updater (encrypted for this Windows user).'
    }
    if ($ready) {
        Say 'All done.'
        exit 0
    }
    Install-App $key
    $exe = Join-Path $InstallDir $ProgramName
    if (Test-Path $exe) { Remove-Item $exe -Force -ErrorAction SilentlyContinue }   # set up from the code this time

    # 2. Python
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
    $envPython = if ($OnWindows) { Join-Path $envDir 'Scripts\python.exe' } else { Join-Path $envDir 'bin/python' }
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
