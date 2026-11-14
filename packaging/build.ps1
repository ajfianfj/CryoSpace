# Builds release\CryoSpace-<version>\ with CryoSpace.exe and the tester guide, then zips it.
# Run from the repo root:  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$py = Join-Path $root ".venv\Scripts\python.exe"
$version = & $py -c "import cryospace; print(cryospace.__version__)"
& $py -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "tests failed" }
& $py -m PyInstaller --noconfirm --onefile --console --name CryoSpace `
    --add-data "$root/src/cryospace/data/*.json;cryospace/data" `
    --distpath build/dist --workpath build/work --specpath build `
    packaging/entry.py
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed" }
$out = Join-Path $root "release\CryoSpace-$version"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory $out | Out-Null
Copy-Item build\dist\CryoSpace.exe $out
Copy-Item packaging\测试说明.txt $out
$zip = "$out.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "$out\*" -DestinationPath $zip
Write-Host "Built $zip"
