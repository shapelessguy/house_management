# llama-server with CUDA, from llama.cpp's own releases: the newest Windows build for the highest
# CUDA the NVIDIA driver supports, with its CUDA runtime, unpacked into $env:CYANMANAGER_TOOLS\llama.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Windows PowerShell 5.1 downloads many times slower while it draws one
$dest = Join-Path $env:CYANMANAGER_TOOLS "llama"

$line = (& nvidia-smi -q) | Select-String -Pattern '^\s*CUDA (UMD )?Version\s*:\s*([\d.]+)' | Select-Object -First 1
if (-not $line) { Write-Error "no NVIDIA driver (nvidia-smi) found" }
$driver = [version]$line.Matches[0].Groups[2].Value
Write-Output "the driver supports CUDA $driver"

$pick = $null
# into a variable first: Windows PowerShell 5.1 hands a JSON array to foreach as one object
# (one pass, every release's tag joined into $tag: a download URL that is not found)
$releases = Invoke-RestMethod "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"
foreach ($rel in $releases) {
    $names = $rel.assets.name
    $builds = foreach ($n in $names) {
        if ($n -match '^llama-.*-bin-win-cuda-([\d.]+)-x64\.zip$' -and [version]$Matches[1] -le $driver) {
            $v = $Matches[1]
            [pscustomobject]@{ Cuda = [version]$v; Bin = $n; Rt = ($names | Where-Object { $_ -like "cudart-*win-cuda-$v-x64.zip" } | Select-Object -First 1) }
        }
    }
    if ($builds) { $pick = $builds | Sort-Object Cuda -Descending | Select-Object -First 1; $tag = $rel.tag_name; break }
}
if (-not $pick) { Write-Error "no llama.cpp release has a Windows CUDA build for CUDA $driver" }

$url = "https://github.com/ggml-org/llama.cpp/releases/download/$tag"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
try {
    $new = "$dest.new"
    if (Test-Path $new) { Remove-Item -Recurse -Force $new }
    foreach ($f in @($pick.Bin, $pick.Rt) | Where-Object { $_ }) {
        Write-Output "downloading $f"
        Invoke-WebRequest "$url/$f" -OutFile (Join-Path $tmp $f)
        Expand-Archive (Join-Path $tmp $f) -DestinationPath $new -Force
    }
    if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
    Move-Item $new $dest
    Write-Output "llama-server $tag in $dest"
} finally { Remove-Item -Recurse -Force $tmp }
