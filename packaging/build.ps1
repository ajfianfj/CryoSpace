# Builds release\CryoSpace-<version>\ with:
#   CryoSpace.exe      - the desktop app (windowed; also runs the hidden background commands)
#   cryospace-cli.exe  - the command line
#   测试说明.txt        - the tester guide
# then zips the folder. Run from the repo root:
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$version = & $py -c "import cryospace; print(cryospace.__version__)"
# A running copy keeps its files locked: deleting the old folder would stop halfway and
# leave it broken. Check before touching anything.
$out = Join-Path $root "release\CryoSpace-$version"
$running = Get-Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($out, [StringComparison]::OrdinalIgnoreCase) }
if ($running) { throw "CryoSpace is running from $out - close it first, then build again" }
$env:QT_QPA_PLATFORM = "offscreen"
& $py -m pytest -q -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { throw "tests failed" }
Remove-Item Env:\QT_QPA_PLATFORM

$data = "$root/src/cryospace/data/*.json;cryospace/data"
$icons = "$root/src/cryospace/gui/icons/*;cryospace/gui/icons"
$icon = "$root/src/cryospace/gui/icons/cryospace.ico"
# Desktop app: one folder (starts fast; PySide6 is large).
& $py -m PyInstaller --noconfirm --windowed --onedir --name CryoSpace --icon $icon `
    --add-data $data --add-data $icons `
    --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts `
    --exclude-module PySide6.QtDataVisualization --exclude-module PySide6.QtPdf `
    --distpath build/dist --workpath build/work --specpath build `
    packaging/gui_entry.py
if ($LASTEXITCODE -ne 0) { throw "pyinstaller (gui) failed" }
# Command line: one file, placed inside the app folder.
& $py -m PyInstaller --noconfirm --onefile --console --name cryospace-cli --icon $icon `
    --add-data $data --exclude-module PySide6 `
    --distpath build/dist/CryoSpace --workpath build/work-cli --specpath build `
    packaging/entry.py
if ($LASTEXITCODE -ne 0) { throw "pyinstaller (cli) failed" }

$out = Join-Path $root "release\CryoSpace-$version"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
Copy-Item build\dist\CryoSpace $out -Recurse
Copy-Item packaging\测试说明.txt $out
$zip = "$out.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "$out\*" -DestinationPath $zip
Write-Host "Built $zip"
