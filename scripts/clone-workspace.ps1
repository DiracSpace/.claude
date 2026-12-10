#Requires -Version 7.0
<#
.SYNOPSIS
    Clones Personal-Vault and the work, startup and personal repositories into one folder per world.

.DESCRIPTION
    1. Clones Personal-Vault to <Root>/Personal-Vault (always first, always the same URL).
    2. Reads the repository lists from -ListFile (default: <Root>/Personal-Vault/Workspace/repos.txt).
    3. Clones the lists in parallel:
         [work]     -> <Root>/edwire/<repo>
         [startup]  -> <Root>/constelutions/<repo>
         [personal] -> <Root>/personal/<repo>

    Existing folders are skipped, never overwritten. URLs are used exactly as written, so the SSH host
    alias in each URL (github-edwire, github-diracspace) picks the account and key.

    List file format (see repos.example.txt):
        [work]
        git@github-edwire:Owner/repo.git
        [personal]
        git@github-diracspace:Owner/.claude.git  dotclaude   # optional 2nd column: folder name

.EXAMPLE
    ./clone-workspace.ps1 -WhatIf
.EXAMPLE
    ./clone-workspace.ps1 -Root D:\Workspace -ThrottleLimit 1
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [string] $Root = (Join-Path $HOME 'Documents'),
    [string] $ListFile,
    [ValidateRange(1, 16)]
    [int] $ThrottleLimit = 4
)

$ErrorActionPreference = 'Stop'

$VaultUrl = 'git@github-diracspace:DiracSpace/Personal-Vault.git'
$SectionFolders = @{ work = 'edwire'; startup = 'constelutions'; personal = 'personal' }

function Get-RepoFolderName([string] $Url) {
    ($Url.TrimEnd('/') -split '[/:]')[-1] -replace '\.git$', ''
}

function Read-RepoList([string] $Path) {
    $section = $null
    $lineNumber = 0
    foreach ($rawLine in Get-Content -LiteralPath $Path) {
        $lineNumber++
        $line = ($rawLine -replace '(^|\s)#.*$', '').Trim()
        if (-not $line) { continue }

        if ($line -match '^\[(\w+)\]$') {
            $section = $Matches[1].ToLowerInvariant()
            if (-not $SectionFolders.ContainsKey($section)) {
                throw "${Path}:${lineNumber}: unknown section [$section]; expected [work], [startup] or [personal]."
            }
            continue
        }
        if (-not $section) { throw "${Path}:${lineNumber}: repository listed before any [section]." }

        $url, $folder = $line -split '\s+', 2
        if (-not $folder) { $folder = Get-RepoFolderName $url }
        [pscustomobject]@{
            Url         = $url
            Section     = $section
            Destination = Join-Path $Root $SectionFolders[$section] $folder
        }
    }
}

function Test-WindowsOpenSsh {
    # Bitwarden's SSH agent listens on the Windows OpenSSH named pipe; Git for Windows' bundled ssh cannot reach it.
    if (-not $IsWindows -or $env:GIT_SSH_COMMAND -or $env:GIT_SSH) { return }
    $sshCommand = git config --get core.sshCommand
    if ($sshCommand -notmatch 'System32[\\/]OpenSSH') {
        Write-Warning ("git is not using Windows OpenSSH, so the Bitwarden SSH agent may be unreachable. Fix with:`n" +
            '  git config --global core.sshCommand "C:/Windows/System32/OpenSSH/ssh.exe"')
    }
}

Test-WindowsOpenSsh

$vaultPath = Join-Path $Root 'Personal-Vault'
if (Test-Path -LiteralPath $vaultPath) {
    Write-Host "Personal-Vault already at $vaultPath"
}
elseif ($PSCmdlet.ShouldProcess($vaultPath, "git clone $VaultUrl")) {
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    git clone $VaultUrl $vaultPath
    if ($LASTEXITCODE -ne 0) { throw "Cloning Personal-Vault failed (exit $LASTEXITCODE)." }
}

if (-not $ListFile) { $ListFile = Join-Path $vaultPath 'Workspace' 'repos.txt' }
if (-not (Test-Path -LiteralPath $ListFile)) {
    if ($WhatIfPreference) {
        Write-Host "List file $ListFile does not exist yet; pass -ListFile to preview the rest."
        return
    }
    throw "List file not found: $ListFile"
}

$skipped = [System.Collections.Generic.List[object]]::new()
$pending = [System.Collections.Generic.List[object]]::new()
foreach ($repo in Read-RepoList $ListFile) {
    if (Test-Path -LiteralPath $repo.Destination) {
        $skipped.Add([pscustomobject]@{ Status = 'skipped'; Destination = $repo.Destination; Detail = 'folder exists' })
    }
    elseif ($PSCmdlet.ShouldProcess($repo.Destination, "git clone $($repo.Url)")) {
        $pending.Add($repo)
    }
}

$templateDir = Join-Path $PSScriptRoot 'worktreeinclude'

$cloned = $pending | ForEach-Object -ThrottleLimit $ThrottleLimit -Parallel {
    New-Item -ItemType Directory -Force -Path (Split-Path $_.Destination) | Out-Null
    $output = git clone --quiet $_.Url $_.Destination 2>&1
    if ($LASTEXITCODE -ne 0) {
        return [pscustomobject]@{ Status = 'failed'; Destination = $_.Destination; Detail = "$($output | Select-Object -Last 1)".Trim() }
    }

    # A repo that ships its own .worktreeinclude keeps it; otherwise install the world's template, excluded so it is never committed.
    $detail = ''
    $target = Join-Path $_.Destination '.worktreeinclude'
    $template = Join-Path $using:templateDir "$($_.Section).worktreeinclude"
    if (-not (Test-Path -LiteralPath $target) -and (Test-Path -LiteralPath $template)) {
        $exclude = git -C $_.Destination rev-parse --path-format=absolute --git-path info/exclude
        New-Item -ItemType Directory -Force -Path (Split-Path $exclude) | Out-Null
        Add-Content -LiteralPath $exclude -Value '.worktreeinclude' -ErrorAction Stop
        Copy-Item -LiteralPath $template -Destination $target
        $detail = "+ $($_.Section) .worktreeinclude"
    }
    [pscustomobject]@{ Status = 'cloned'; Destination = $_.Destination; Detail = $detail }
}

$results = @($skipped) + @($cloned) | Where-Object { $_ }
if ($results) {
    $results |
        Sort-Object Status, Destination |
        Select-Object Status, @{ Name = 'Folder'; Expression = { [IO.Path]::GetRelativePath($Root, $_.Destination) } }, Detail |
        Format-Table -AutoSize -Wrap
}

$failed = @($results | Where-Object Status -eq 'failed')
if ($failed.Count -gt 0) {
    Write-Error "$($failed.Count) clone(s) failed." -ErrorAction Continue
    exit 1
}
