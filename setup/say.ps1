# say.sh for the .bat files: `say.ps1 KEY` prints a text, `say.ps1 KEY FIX AGAIN` a problem, its fix, what to run then.
param([string]$Key, [string]$Fix, [string]$Again)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$lang = (Get-UICulture).TwoLetterISOLanguageName
$settings = Join-Path $PSScriptRoot '..\data\settings.json'
if (Test-Path $settings) {
  try {
    $saved = Get-Content -Raw -Encoding UTF8 $settings | ConvertFrom-Json
    if ($saved.welcomed) { $lang = $saved.speech_language }
  } catch { }  # unreadable: the system's language
}
$file = Join-Path $PSScriptRoot "defaults\languages\$lang.json"
if (-not (Test-Path $file)) { $file = Join-Path $PSScriptRoot 'defaults\languages\en.json' }
$text = (Get-Content -Raw -Encoding UTF8 $file | ConvertFrom-Json).setup
if (-not $Fix) { Write-Host $text.$Key; exit }
Write-Host "  $($text.blocking)  $($text.$Key)"
Write-Host "      -> $Fix"
Write-Host "      $($text.then) $Again"
