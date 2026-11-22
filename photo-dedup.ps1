<#
.SYNOPSIS
  Run photo-dedup on any folder without typing Docker commands.

.EXAMPLE
  .\photo-dedup.ps1 auto  "D:\Photos\birthday"      # index, pick best shots, write report
  .\photo-dedup.ps1 apply "D:\Photos\birthday" --confirm
  .\photo-dedup.ps1 fix   "D:\Photos\birthday"
  .\photo-dedup.ps1 clean "D:\Photos\birthday" --cache --confirm
  .\photo-dedup.ps1 build                            # rebuild the image after code changes
#>
$ErrorActionPreference = 'Stop'
$image = 'photo-dedup:latest'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$command = if ($args.Count -ge 1) { [string]$args[0] } else { '--help' }

if ($command -eq 'build') {
    docker build -t $image $here
    exit $LASTEXITCODE
}
docker image inspect $image *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Building the photo-dedup image (first run only)..."
    docker build -t $image $here
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# Commands that take no folder.
if ($command -in @('doctor', '--help', '-h', '--version')) {
    docker run --rm $image $command
    exit $LASTEXITCODE
}
if ($args.Count -lt 2) {
    Write-Error "usage: photo-dedup.ps1 <command> <folder> [options]   (photo-dedup.ps1 --help lists commands)"
}
$folder = (Resolve-Path -LiteralPath ([string]$args[1])).Path
if (-not (Test-Path -LiteralPath $folder -PathType Container)) { Write-Error "not a folder: $folder" }
$rest = @(); if ($args.Count -gt 2) { $rest = $args[2..($args.Count - 1)] }

# -t gives live progress bars when run from a terminal. --rm removes the
# container afterwards, so nothing is left behind outside the photo folder.
$tty = @(); if (-not [Console]::IsOutputRedirected) { $tty = @('-t') }
docker run --rm @tty -v "${folder}:/media" $image $command /media @rest
$code = $LASTEXITCODE

if ($code -eq 0 -and $command -in @('auto', 'report')) {
    Write-Host "`nReport: $(Join-Path $folder '.photo-dedup\report.html')"
}
exit $code
