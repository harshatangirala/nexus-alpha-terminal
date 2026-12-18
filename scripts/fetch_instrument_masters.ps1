# Download Dhan's PUBLIC instrument masters (no credentials) into data/cache for full-catalog search.
# The backend loads them at startup if present; restart it after refreshing.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$targets = @{
    "$root\data\cache\dhan_in\api-scrip-master-detailed.csv" = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
    "$root\data\cache\dhan_us\us-stock-scrip-master.csv"     = "https://api-global-stocks.dhan.co/api-data/us-stock-scrip-master.csv"
}
foreach ($dest in $targets.Keys) {
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    Invoke-WebRequest -Uri $targets[$dest] -OutFile $dest -UseBasicParsing
    "{0}  {1:N1} MB" -f $dest, ((Get-Item $dest).Length / 1MB)
}
