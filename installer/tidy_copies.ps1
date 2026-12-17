# Removes other copies of MTG Card Scanner from this PC, keeping the one in -Keep.
# Run by Setup (install.ps1) after installing, and by the app after an update.
#
# What counts as another copy, found by what it is rather than by its name:
#  - shortcuts (Desktop, OneDrive Desktop, Start menu) that start MTG Card Scanner from somewhere
#    other than -Keep, start a copy that's gone, or repeat another shortcut in the same folder;
#  - install folders of the app elsewhere (from those shortcuts, from Windows' "Installed apps"
#    list and from the usual install place). A folder is only removed when it's clearly an install
#    of this app: it holds the program (or the app's code in an "app" folder) and is named
#    "MTG Card Scanner..." or has the app's uninstaller in it;
#  - their entries in Windows' "Installed apps" list.
# Copies that are running are closed first. Your collection (in .mtg_scanner) is never touched, and
# neither is a program file lying loose in a folder like Downloads: only its shortcuts go.
# Prints one line per thing removed or left alone; -DryRun only lists them.
param([Parameter(Mandatory = $true)][string]$Keep,
      [string[]]$Desktops = @(),        # (default: this user's Desktop folders, OneDrive's too)
      [string[]]$StartMenus = @(),      # (default: this user's Start menu)
      [string]$LocalAppData = $env:LOCALAPPDATA,
      [string]$UninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
      [string]$SettingsKey = 'HKCU:\Software\MTG Card Scanner',
      [string]$ShortcutMap = '',      # (tests on a PC without Windows shortcuts: a JSON file of them)
      [switch]$DryRun)

$ErrorActionPreference = 'Continue'
$App = 'MTG Card Scanner'
$Programs = @("$App.exe", 'MTG-Card-Scanner.exe', "$App.old.exe")
$OnWindows = -not ($PSVersionTable.PSEdition -eq 'Core' -and -not $IsWindows)
$Sep = [IO.Path]::DirectorySeparatorChar

function Norm-Path([string]$path) {
    if (-not $path) { return '' }
    try { $path = [IO.Path]::GetFullPath($path) } catch { return '' }
    return $path.TrimEnd('\', '/')
}

function Same([string]$a, [string]$b) { return (Norm-Path $a) -and ((Norm-Path $a) -ieq (Norm-Path $b)) }

function Inside([string]$path, [string]$dir) {
    $p, $d = (Norm-Path $path), (Norm-Path $dir)
    return $p -and $d -and ($p -ieq $d -or $p.StartsWith($d + $Sep, [StringComparison]::OrdinalIgnoreCase))
}

$Keep = Norm-Path $Keep
$HomeDir = Norm-Path $HOME
if (-not $Desktops) {
    $Desktops = @([Environment]::GetFolderPath('Desktop'), (Join-Path $HOME 'Desktop'))
    $Desktops += @(Get-ChildItem -Path $HOME -Directory -Filter 'OneDrive*' -ErrorAction SilentlyContinue |
                   ForEach-Object { Join-Path $_.FullName 'Desktop' })
}
if (-not $StartMenus) { $StartMenus = @([Environment]::GetFolderPath('Programs')) }
# (several folders can come as one "folder|folder" text: Windows paths never hold a |)
$Desktops = @($Desktops | ForEach-Object { $_ -split '\|' })
$StartMenus = @($StartMenus | ForEach-Object { $_ -split '\|' })
$Desktops = @($Desktops | Where-Object { $_ -and (Test-Path $_) } | ForEach-Object { Norm-Path $_ } | Select-Object -Unique)
$StartMenus = @($StartMenus | Where-Object { $_ -and (Test-Path $_) } | ForEach-Object { Norm-Path $_ } | Select-Object -Unique)

# Folders that are never removed whole, whatever is in them.
$Protected = @($HomeDir, (Join-Path $HOME '.mtg_scanner'), (Join-Path $HOME 'Downloads'), (Join-Path $HOME 'Documents'),
               (Join-Path $HOME 'AppData'), $LocalAppData, (Join-Path $LocalAppData 'Programs'), $env:APPDATA,
               $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:SystemRoot, $env:TEMP) + $Desktops + $StartMenus |
             Where-Object { $_ } | ForEach-Object { Norm-Path $_ }

function Say([string]$text) { Write-Output $text }

# ------------------------------------------------------------------ shortcuts
$fakeLinks = @{}
if ($ShortcutMap) {
    (Get-Content $ShortcutMap -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $fakeLinks[(Norm-Path $_.Name)] = $_.Value }
}
$shell = $null
if ($OnWindows -and -not $ShortcutMap) { try { $shell = New-Object -ComObject WScript.Shell } catch { } }

function Read-Link([string]$path) {
    # (target, arguments) of a shortcut
    if ($fakeLinks.ContainsKey((Norm-Path $path))) { $l = $fakeLinks[(Norm-Path $path)]; return @([string]$l.target, [string]$l.args) }
    if ($shell) { try { $l = $shell.CreateShortcut($path); return @([string]$l.TargetPath, [string]$l.Arguments) } catch { } }
    return @('', '')
}

function Install-Of([string]$target, [string]$arguments) {
    # The install folder a shortcut starts the app from, or '' if it doesn't start the app.
    $leaf = Split-Path $target -Leaf
    if ($Programs -contains $leaf) { return Norm-Path (Split-Path $target -Parent) }
    if ($leaf -match '^pythonw?\.exe$' -and $arguments -match '"?([^"]*[\\/]app[\\/]run_scanner\.py)"?') {
        return Norm-Path (Split-Path (Split-Path $Matches[1] -Parent) -Parent)
    }
    return ''
}

$installs = New-Object System.Collections.Generic.List[string]
$links = @()
foreach ($folder in $Desktops + $StartMenus) {
    $recurse = $StartMenus -contains $folder
    foreach ($f in Get-ChildItem -Path $folder -Filter '*.lnk' -File -Recurse:$recurse -ErrorAction SilentlyContinue) {
        $target, $arguments = Read-Link $f.FullName
        $dir = Install-Of $target $arguments
        $named = $f.BaseName -like "$App*"
        if (-not $dir -and -not ($named -and $target -and -not (Test-Path $target))) { continue }
        $links += [pscustomobject]@{ Path = $f.FullName; Folder = (Norm-Path $f.DirectoryName); Name = $f.Name
                                     Install = $dir; Works = ($target -and (Test-Path $target)) }
        if ($dir -and -not (Same $dir $Keep)) { $installs.Add($dir) }
    }
}

$removedLinks = 0
foreach ($group in $links | Group-Object Folder) {
    # in each folder: one working shortcut to the kept copy stays (the plain-named one if there is one)
    $keepers = @($group.Group | Where-Object { $_.Works -and (Same $_.Install $Keep) } |
                 Sort-Object @{ Expression = { $_.Name -ne "$App.lnk" } }, Name)
    $stay = if ($keepers) { $keepers[0].Path } else { '' }
    foreach ($l in $group.Group) {
        if ($l.Path -eq $stay) { continue }
        $why = if (-not $l.Works) { "its program is gone" } elseif (-not (Same $l.Install $Keep)) { "another copy" } else { "a second one" }
        if (-not $DryRun) { Remove-Item -LiteralPath $l.Path -Force -ErrorAction SilentlyContinue }
        if ($DryRun -or -not (Test-Path -LiteralPath $l.Path)) { Say "Removed shortcut ($why): $($l.Path)"; $removedLinks++ }
    }
}

# ------------------------------------------------------------- other installs
$entries = @()
if ($OnWindows -and (Test-Path $UninstallKey)) {
    foreach ($k in Get-ChildItem -Path $UninstallKey -ErrorAction SilentlyContinue) {
        $p = Get-ItemProperty -Path $k.PSPath -ErrorAction SilentlyContinue
        if ($p -and ([string]$p.DisplayName) -like "$App*") {
            $entries += [pscustomobject]@{ Key = $k.PSPath; Install = (Norm-Path ([string]$p.InstallLocation)) }
            if ($p.InstallLocation) { $installs.Add((Norm-Path ([string]$p.InstallLocation))) }
        }
    }
}
if ($OnWindows -and (Test-Path $SettingsKey)) {
    $d = (Get-ItemProperty -Path $SettingsKey -ErrorAction SilentlyContinue).InstallDir
    if ($d) { $installs.Add((Norm-Path ([string]$d))) }
}
if ($LocalAppData) {
    Get-ChildItem -Path (Join-Path $LocalAppData 'Programs') -Directory -Filter "$App*" -ErrorAction SilentlyContinue |
        ForEach-Object { $installs.Add((Norm-Path $_.FullName)) }
}

function Is-Install([string]$dir) {
    if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) { return $false }
    if ((Inside $Keep $dir) -or (Inside $dir $Keep)) { return $false }      # the copy we keep, or holds it
    foreach ($p in $Protected) { if (Same $dir $p) { return $false } }
    if (Inside (Join-Path $HOME '.mtg_scanner') $dir) { return $false }     # never the collection
    $has = ($Programs | Where-Object { Test-Path -LiteralPath (Join-Path $dir $_) }) -or
           (Test-Path -LiteralPath (Join-Path $dir (Join-Path 'app' 'run_scanner.py')))
    $ours = ((Split-Path $dir -Leaf) -like "$App*") -or (Test-Path -LiteralPath (Join-Path $dir 'Uninstall.exe'))
    return [bool]($has -and $ours)
}

$removedCopies = 0
$gone = New-Object System.Collections.Generic.List[string]
foreach ($dir in $installs | Select-Object -Unique) {
    if (Same $dir $Keep) { continue }
    if (-not (Is-Install $dir)) {
        if ($dir -and (Test-Path -LiteralPath $dir) -and -not (Inside $Keep $dir)) {
            Say "Left alone (not clearly a copy of the app, or a folder that holds other things): $dir"
        }
        continue
    }
    if (-not $DryRun) {
        # close it if it's running, then remove it
        Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and (Inside $_.Path $dir) } |
            ForEach-Object { try { $_.Kill(); $_.WaitForExit(5000) | Out-Null } catch { } }
        Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($DryRun -or -not (Test-Path -LiteralPath $dir)) { Say "Removed old copy: $dir"; $removedCopies++; $gone.Add($dir) }
    else { Say "Couldn't fully remove (a file in it is in use): $dir" }
}

# "Installed apps" entries for copies that are gone (the kept copy's own entry stays)
foreach ($e in $entries) {
    if ($e.Install -and (Same $e.Install $Keep)) { continue }
    $there = $e.Install -and (Test-Path -LiteralPath $e.Install) -and -not ($gone | Where-Object { Same $_ $e.Install })
    if ($there) { continue }                                       # a copy that was left alone
    if (-not $DryRun) { Remove-Item -Path $e.Key -Recurse -Force -ErrorAction SilentlyContinue }
    Say "Removed from Installed apps: $(if ($e.Install) { $e.Install } else { $e.Key })"
}

Say "Done: $removedCopies old copies and $removedLinks shortcuts removed."
