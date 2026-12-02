<#
Sets the app's secrets on Fly.io. Run this yourself, in your own terminal:

    .\deploy\set-secrets.ps1 -App <your-app-name>

It reads your Anthropic API key from your Windows user settings, your Garmin
session tokens from ~/.garminconnect, and your private coach notes from
data/coach_notes.md; asks you for the Google sign-in values; generates a
random session secret; and sends everything to Fly over stdin, so no secret
appears on screen, in a command line, or in your shell history.
#>
param([Parameter(Mandatory = $true)][string]$App)
$ErrorActionPreference = "Stop"

$tokensPath = Join-Path $HOME ".garminconnect\garmin_tokens.json"
$notesPath = Join-Path $PSScriptRoot "..\data\coach_notes.md"

$apiKey = [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User")
if (-not $apiKey) { throw "ANTHROPIC_API_KEY is not set in your Windows user settings." }
if (-not (Test-Path $tokensPath)) { throw "No Garmin tokens at $tokensPath. Run garmin_login.py first." }

$clientId = (Read-Host "Google OAuth client ID").Trim()
$secure = Read-Host "Google OAuth client secret (hidden)" -AsSecureString
$clientSecret = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)).Trim()
$email = (Read-Host "Google account allowed to sign in").Trim().ToLower()

$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$sessionSecret = [Convert]::ToBase64String($bytes)

$lines = @(
    "ANTHROPIC_API_KEY=$apiKey",
    "GOOGLE_CLIENT_ID=$clientId",
    "GOOGLE_CLIENT_SECRET=$clientSecret",
    "ALLOWED_EMAILS=$email",
    "SESSION_SECRET=$sessionSecret",
    "GARMIN_TOKENS_B64=$([Convert]::ToBase64String([IO.File]::ReadAllBytes($tokensPath)))"
)
if (Test-Path $notesPath) {
    $lines += "COACH_NOTES_B64=$([Convert]::ToBase64String([IO.File]::ReadAllBytes($notesPath)))"
}
$lines += "SECRETS_SET_AT=$(Get-Date -Format s)"  # a harmless last line

# Windows PowerShell puts a UTF-8 byte-order mark in front of text piped to a
# program when the console's input encoding includes one, which would turn the
# first name into "﻿ANTHROPIC_API_KEY". Send plain UTF-8 for this one call.
$utf8NoBom = New-Object System.Text.UTF8Encoding $false
$previousInput = [Console]::InputEncoding
$previousOutput = $OutputEncoding
try {
    [Console]::InputEncoding = $utf8NoBom
    $OutputEncoding = $utf8NoBom
    ($lines -join "`n") | fly secrets import --app $App --stage
    $exitCode = $LASTEXITCODE
} finally {
    [Console]::InputEncoding = $previousInput
    $OutputEncoding = $previousOutput
}
if ($exitCode -ne 0) { throw "fly secrets import failed." }
Write-Host "Secrets staged for $App (values not shown). They take effect on the next deploy."
