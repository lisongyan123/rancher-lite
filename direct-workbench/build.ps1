$ErrorActionPreference='Stop'
$source=$PSScriptRoot
$kubectl=(Get-Command kubectl.exe).Source
$work=Join-Path $env:TEMP 'rl-build'
$assets=Get-ChildItem $source -File | Where-Object Extension -in '.js','.css','.html',''
$extra=foreach ($item in $assets) { '--add-data'; $item.FullName+';.' }
python -m PyInstaller --clean --noconfirm --onefile --name Rancher-Lite --distpath (Split-Path $source) --specpath $work --workpath "$work/obj" --add-binary "$kubectl;." @extra "$source/main.py"
