# Release ORGANizer: set the version, rebuild the manual, build the engine, run
# the tests, build and check the Windows package, then commit, tag and push to
# GitHub. The manual needs LuaLaTeX.
#
#   .\tools\release.ps1 -Version 0.2.0
#   .\tools\release.ps1 -Version 0.2.0 -NoPush    # rehearsal: no commit, tag or push
#   .\tools\release.ps1 -Version 0.2.0 --no-test   # skip the tests; nothing is published
#   .\tools\release.ps1 -Version 0.2.0 --no-test --force-push    # publish untested
#
# Stops at the first failure; until the release commit nothing is published and
# the version file and the manual PDF are restored.
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [switch]$NoPush,
    [switch]$NoTest,
    [switch]$ForcePush,    # publish although -NoTest; not "git push --force"
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

$unknown = @()
foreach ($flag in $Rest) {
    if ($flag -eq "--no-test") { $NoTest = $true }
    elseif ($flag -eq "--force-push") { $ForcePush = $true }
    else { $unknown += $flag }
}

# Native programs report failure through their exit code, checked in Invoke-Step
# ("Stop" would also abort on ordinary git messages written to stderr).
$ErrorActionPreference = "Continue"

$Root = Split-Path -Parent $PSScriptRoot
$VersionFile = Join-Path $Root "organizer\__init__.py"
$ManualPdf = Join-Path $Root "docs\manual\ORGANizer-Manual.pdf"
$Tag = "v$Version"
$CheckDir = "build/release-check"

function Invoke-Step([string]$Title, [scriptblock]$Command) {
    Write-Host "`n== $Title ==" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Title failed (exit code $LASTEXITCODE)." }
}

function Set-Version([string]$Text) {
    [IO.File]::WriteAllText($VersionFile, $Text, (New-Object Text.UTF8Encoding $false))
}

function Invoke-SelfTest {
    Remove-Item -Recurse -Force $CheckDir -ErrorAction SilentlyContinue
    Invoke-Step "Make a sample set for the package check" {
        py -3.13 -c "from tests.voicelib.builders import make_mini_set; make_mini_set('$CheckDir/set')"
    }
    Invoke-Step "Check the package (sound engine and import)" {
        $check = Start-Process "dist\ORGANizer\ORGANizer.exe" -Wait -PassThru -ErrorAction Stop `
            -ArgumentList "--self-test", "$CheckDir/report.json", "$CheckDir/set", "$CheckDir/lib"
        Get-Content "$CheckDir/report.json" -ErrorAction SilentlyContinue
        $global:LASTEXITCODE = $check.ExitCode
    }
}

Push-Location $Root
$original = $null
$originalManual = $null
$committed = $false
try {
    if ($unknown) { throw "Unknown argument: $($unknown -join ' ')" }
    if ($NoPush -and $ForcePush) { throw "-NoPush and --force-push contradict each other." }
    $publish = -not $NoPush -and (-not $NoTest -or $ForcePush)
    if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "The version must look like 1.2.3." }
    if ((git branch --show-current) -ne "main") { throw "Release from the main branch." }
    if (git status --porcelain) { throw "There are uncommitted changes; commit or stash them first." }
    if (git tag -l $Tag) { throw "The tag $Tag already exists." }
    if ($publish) {
        Invoke-Step "Fetch from GitHub" { git fetch --quiet origin }
        if (git ls-remote --tags origin "refs/tags/$Tag") { throw "The tag $Tag already exists on GitHub." }
        if ((git rev-list --count "HEAD..origin/main") -ne "0") { throw "main is behind origin/main; pull first." }
    }

    $original = [IO.File]::ReadAllText($VersionFile)
    $originalManual = [IO.File]::ReadAllBytes($ManualPdf)
    Set-Version ($original -replace '__version__ = "[^"]*"', "__version__ = `"$Version`"")

    # The cover carries the version, so a new version means a new PDF.
    if (git status --porcelain -- $VersionFile) {
        Invoke-Step "Build the manual" { py -3.13 tools/build_docs.py }
    }
    Invoke-Step "Build the sound engine" { py -3.13 tools/build_engine.py }
    if ($NoTest) {
        Write-Host "`nTests skipped." -ForegroundColor Yellow
    } else {
        Invoke-Step "Run the tests" { py -3.13 -m pytest }
    }
    Invoke-Step "Build the package" { py -3.13 tools/build_app.py }
    Invoke-SelfTest

    if (-not $publish) {
        Write-Host "`nPackage built and checked; nothing was committed, tagged or pushed." -ForegroundColor Green
    } else {
        if (git status --porcelain -- $VersionFile $ManualPdf) {
            Invoke-Step "Commit the version" {
                git commit --quiet -m "release: $Version" -- $VersionFile $ManualPdf
            }
        }
        $committed = $true
        Invoke-Step "Tag $Tag" { git tag $Tag }
        Invoke-Step "Push to GitHub (if this fails: git push --atomic origin main $Tag)" {
            git push --atomic origin main $Tag
        }
        Write-Host "`nReleased $Tag. Package: dist\ORGANizer-$Version-win64.zip" -ForegroundColor Green
    }
} catch {
    Write-Host "`nRELEASE STOPPED: $_" -ForegroundColor Red
    exit 1
} finally {
    if ($original -ne $null -and -not $committed) { Set-Version $original }
    if ($originalManual -ne $null -and -not $committed) {
        [IO.File]::WriteAllBytes($ManualPdf, $originalManual)
    }
    Pop-Location
}
