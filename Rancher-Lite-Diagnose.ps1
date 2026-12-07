param(
    [Parameter(Mandatory=$true)][string]$Kubeconfig,
    [string]$Context,
    [string]$Kubectl = (Join-Path $PSScriptRoot 'kubectl.exe')
)
$ErrorActionPreference = 'Stop'
$configPath = (Resolve-Path -LiteralPath $Kubeconfig).Path
if (-not (Test-Path -LiteralPath $Kubectl -PathType Leaf)) {
    $Kubectl = (Get-Command kubectl.exe -ErrorAction Stop).Source
}
$logPath = Join-Path $env:TEMP ('rancher-lite-diagnose-{0:yyyyMMdd-HHmmss-fff}.log' -f (Get-Date))
function Write-Report([string]$Message) {
    $line = '{0:HH:mm:ss} {1}' -f (Get-Date), $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
    Write-Host $line
}
function Invoke-Probe([string]$Stage, [string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    $output = & $Kubectl @Arguments 2>&1
    $code = $LASTEXITCODE
    # Classify diagnostic text without recording server responses or plugin output.
    $errors = ($output | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] }) -join "`n"
    $category = switch -Regex ($errors) {
        'executable.*not found|file not found in %PATH%|exec:.*cannot find' { 'exec-plugin-missing'; break }
        'interactiveMode|stdin|terminal required' { 'exec-interactive'; break }
        'signature|signing|验签' { 'signature'; break }
        'x509|tls:|certificate' { 'tls-or-certificate'; break }
        'get credentials|exec plugin|exec:|credential plugin' { 'exec-plugin'; break }
        'unauthorized|must be logged in|provide credentials' { 'unauthorized'; break }
        'forbidden' { 'forbidden'; break }
        'no such host|dial tcp|timeout|deadline exceeded|connection refused' { 'network-or-timeout'; break }
        'no such file|cannot find the file|unable to read' { 'missing-file'; break }
        default { if ($code -eq 0) { 'ok' } else { 'unclassified' } }
    }
    Write-Report "$Stage exit=$code result=$category"
    [pscustomobject]@{ Code=$code; Output=$output }
}
$base = @('--kubeconfig', $configPath)
if ($Context) { $base += @('--context', $Context) }
Write-Report 'Rancher Lite kubeconfig diagnostics'
$parsed = Invoke-Probe 'parse' ($base + @('config','view','--minify','-o','json'))
if ($parsed.Code -eq 0) {
    $cfg = ($parsed.Output | Where-Object { $_ -is [string] } | Out-String) | ConvertFrom-Json
    $user = ($cfg.users | Select-Object -First 1).user
    $cluster = ($cfg.clusters | Select-Object -First 1).cluster
    $external = [bool]($cluster.'certificate-authority' -or $user.'client-certificate' -or $user.'client-key' -or $user.tokenFile)
    Write-Report "config execPlugin=$([bool]$user.exec) externalCredentialFiles=$external legacyAuthProvider=$([bool]$user.'auth-provider')"
    if ($external) { Write-Report 'web-import external credential files are rejected by Rancher Lite upload' }
    if ($user.exec) {
        Write-Report "exec-plugin resolvableInShell=$([bool](Get-Command $user.exec.command -CommandType Application -ErrorAction SilentlyContinue))"
    }
    $null = Invoke-Probe 'flatten' ($base + @('config','view','--minify','--flatten','-o','json'))
    $null = Invoke-Probe 'api-version' ($base + @('--request-timeout=8s','get','--raw=/version'))
    $null = Invoke-Probe 'identity' ($base + @('--request-timeout=8s','auth','whoami'))
}
Write-Host "Log: $logPath"

