# Runs piloto on this computer and gives drome's host a way to it, until Ctrl+C.
# The way is an SSH tunnel between the two loopbacks: nothing else on the network reaches piloto.
param([string]$DromeHost = "homelab", [int]$Port = 8790, [switch]$Simulate)
$piloto = Join-Path $PSScriptRoot ".venv\Scripts\piloto.exe"
$arguments = @("serve", "--http", "127.0.0.1:$Port")
if ($Simulate) { $arguments += "--simulate" }
$server = Start-Process $piloto $arguments -NoNewWindow -PassThru
try {
    while (-not $server.HasExited) {
        ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -R "127.0.0.1:${Port}:127.0.0.1:${Port}" $DromeHost
        if (-not $server.HasExited) { Write-Host "The tunnel to $DromeHost ended; trying again in 5 seconds."; Start-Sleep 5 }
    }
} finally {
    # /T: piloto.exe is a launcher, and the server is its child.
    if (-not $server.HasExited) { taskkill /PID $server.Id /T /F | Out-Null }
}
