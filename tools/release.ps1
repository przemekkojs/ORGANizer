# Release ORGANizer: set the version, rebuild the manual, build the engine, run
# the tests, build and check a Windows package of every edition in
# packaging/editions.toml, then commit, tag and push to GitHub. The manual needs
# LuaLaTeX.
#
#   .\tools\release.ps1 -Version 0.2.0
#   .\tools\release.ps1 -Version 0.2.0 -NoPush    # rehearsal: no commit, tag or push
#   .\tools\release.ps1 -Version 0.2.0 --no-test   # skip the tests; nothing is published
#   .\tools\release.ps1 -Version 0.2.0 --no-test --force-push    # publish untested
#   .\tools\release.ps1 -Version 0.2.0 -Edition lite              # one edition only
#   .\tools\release.ps1 -Version 0.2.0 -NoPush -Edition full -NoFit -MaxVoices 64
#
# -NoSynth, -NoSampler, -NoVoiceParams, -NoFit (or --no-*), -MaxVoices and
# -MaxPolyphony build a "custom" package, which is never published.
#
# Stops at the first failure; until the release commit nothing is published and
# the version file and the manual PDF are restored.
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [switch]$NoPush,
    [switch]$NoTest,
    [switch]$ForcePush,    # publish although -NoTest; not "git push --force"
    [string]$Edition,      # one of packaging/editions.toml; default: all of them
    [switch]$NoSynth,
    [switch]$NoSampler,
    [switch]$NoVoiceParams,
    [switch]$NoFit,
    [int]$MaxVoices,
    [int]$MaxPolyphony,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

$unknown = @()
foreach ($flag in $Rest) {
    if ($flag -eq "--no-test") { $NoTest = $true }
    elseif ($flag -eq "--force-push") { $ForcePush = $true }
    elseif ($flag -eq "--no-synth") { $NoSynth = $true }
    elseif ($flag -eq "--no-sampler") { $NoSampler = $true }
    elseif ($flag -eq "--no-voice-params") { $NoVoiceParams = $true }
    elseif ($flag -eq "--no-fit") { $NoFit = $true }
    else { $unknown += $flag }
}

# What build_app.py gets on top of the edition.
$overrides = @()
if ($NoSynth) { $overrides += "--no-synth" }
if ($NoSampler) { $overrides += "--no-sampler" }
if ($NoVoiceParams) { $overrides += "--no-voice-params" }
if ($NoFit) { $overrides += "--no-fit" }
if ($PSBoundParameters.ContainsKey("MaxVoices")) { $overrides += "--max-voices", "$MaxVoices" }
if ($PSBoundParameters.ContainsKey("MaxPolyphony")) { $overrides += "--max-polyphony", "$MaxPolyphony" }

# Native programs report failure through their exit code, checked in Invoke-Step
# ("Stop" would also abort on ordinary git messages written to stderr).
$ErrorActionPreference = "Continue"

$Root = Split-Path -Parent $PSScriptRoot
$VersionFile = Join-Path $Root "organizer\__init__.py"
$ManualPdf = Join-Path $Root "docs\manual\ORGANizer-Manual.pdf"
$ManualVersion = Join-Path $Root "docs\manual\en\version.tex"    # written by build_docs.py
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
$originalManualVersion = $null
$committed = $false
try {
    if ($unknown) { throw "Unknown argument: $($unknown -join ' ')" }
    if ($NoPush -and $ForcePush) { throw "-NoPush and --force-push contradict each other." }
    $publish = -not $NoPush -and (-not $NoTest -or $ForcePush)
    if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "The version must look like 1.2.3." }
    if ($overrides -and -not $NoPush) { throw "A custom package is never published; add -NoPush." }
    $editions = @(Select-String -Path (Join-Path $Root "packaging\editions.toml") -Pattern '^\[([a-z0-9]+)\]' |
        ForEach-Object { $_.Matches[0].Groups[1].Value })
    if ($Edition) {
        if ($editions -cnotcontains $Edition) { throw "Unknown edition $Edition; known: $($editions -join ', ')." }
        $editions = @($Edition)
    }
    if ($publish -and (git branch --show-current) -ne "main") { throw "Release from the main branch." }
    if (git status --porcelain) { throw "There are uncommitted changes; commit or stash them first." }
    if (git tag -l $Tag) { throw "The tag $Tag already exists." }
    if ($publish) {
        Invoke-Step "Fetch from GitHub" { git fetch --quiet origin }
        if (git ls-remote --tags origin "refs/tags/$Tag") { throw "The tag $Tag already exists on GitHub." }
        if ((git rev-list --count "HEAD..origin/main") -ne "0") { throw "main is behind origin/main; pull first." }
    }

    $original = [IO.File]::ReadAllText($VersionFile)
    $originalManual = [IO.File]::ReadAllBytes($ManualPdf)
    $originalManualVersion = [IO.File]::ReadAllBytes($ManualVersion)
    Set-Version ($original -replace '__version__ = "[^"]*"', "__version__ = `"$Version`"")

    # The cover carries the version, so a new version means a new PDF.
    if (git status --porcelain -- $VersionFile) {
        Invoke-Step "Build the manual" { py -3.13 tools/build_docs.py }
    }
    if ($NoTest) {
        Write-Host "`nTests skipped." -ForegroundColor Yellow
    } else {
        # For the tests; each package compiles the engine of its own edition.
        Invoke-Step "Build the sound engine" { py -3.13 tools/build_engine.py }
        Invoke-Step "Run the tests" { py -3.13 -m pytest }
    }
    $packages = @()
    foreach ($name in $editions) {
        Invoke-Step "Build the $name package" { py -3.13 tools/build_app.py --edition $name @overrides }
        Invoke-SelfTest
        $label = if ($overrides) { "$name-custom" } else { $name }
        $packages += "dist\ORGANizer-$Version-$label-win64.zip"
    }

    if (-not $publish) {
        Write-Host "`nBuilt and checked: $($packages -join ', '). Nothing was committed, tagged or pushed." -ForegroundColor Green
    } else {
        if (git status --porcelain -- $VersionFile $ManualPdf $ManualVersion) {
            Invoke-Step "Commit the version" {
                git commit --quiet -m "release: $Version" -- $VersionFile $ManualPdf $ManualVersion
            }
        }
        $committed = $true
        Invoke-Step "Tag $Tag" { git tag $Tag }
        Invoke-Step "Push to GitHub (if this fails: git push --atomic origin main $Tag)" {
            git push --atomic origin main $Tag
        }
        Write-Host "`nReleased $Tag. Packages: $($packages -join ', ')" -ForegroundColor Green
    }
} catch {
    Write-Host "`nRELEASE STOPPED: $_" -ForegroundColor Red
    exit 1
} finally {
    if ($original -ne $null -and -not $committed) { Set-Version $original }
    if ($originalManual -ne $null -and -not $committed) {
        [IO.File]::WriteAllBytes($ManualPdf, $originalManual)
    }
    if ($originalManualVersion -ne $null -and -not $committed) {
        [IO.File]::WriteAllBytes($ManualVersion, $originalManualVersion)
    }
    Pop-Location
}
