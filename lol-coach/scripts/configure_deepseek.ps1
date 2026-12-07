# Windows PowerShell 5.1 and PowerShell 7.
$ErrorActionPreference = 'Stop'
if ($args.Count) {
    throw 'Run this script without arguments. Enter the key at the hidden prompt.'
}
$secureKey = Read-Host 'DeepSeek API key (hidden; leave empty to cancel)' -AsSecureString
$keyBuffer = [IntPtr]::Zero
try {
    if ($null -eq $secureKey -or $secureKey.Length -eq 0) {
        Write-Host 'Cancelled.'
        return
    }
    $keyBuffer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    $keyText = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyBuffer)
    if ([string]::IsNullOrWhiteSpace($keyText)) {
        Write-Host 'Cancelled.'
        return
    }
    [Environment]::SetEnvironmentVariable('DEEPSEEK_API_KEY', $keyText.Trim(), [EnvironmentVariableTarget]::User)
    Write-Host 'Saved DEEPSEEK_API_KEY for this Windows user. Send or retry a question in the classroom. Restart other apps if needed.'
} finally {
    $keyText = $null
    if ($keyBuffer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyBuffer)
    }
    if ($null -ne $secureKey) {
        $secureKey.Dispose()
    }
}
