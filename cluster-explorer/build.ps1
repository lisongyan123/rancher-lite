$ErrorActionPreference = 'Stop'
$assets = Join-Path $PSScriptRoot 'clusters.html'
$build = Join-Path $env:TEMP 'rancher-cluster-manager-build'
python -m PyInstaller --noconfirm --clean --onefile --windowed --name Rancher-Lite --distpath $PSScriptRoot --specpath $build --workpath (Join-Path $build 'obj') --add-data "$assets;." (Join-Path $PSScriptRoot 'cluster_manager.py')
if ($LASTEXITCODE -ne 0) { throw '构建失败' }
