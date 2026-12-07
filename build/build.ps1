<#
  tela Studio 一键打包
  产物: src\dist\telaStudio\
#>
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$src = Join-Path $repo 'src'

Write-Host "==> repo: $repo"

# 检查依赖
foreach ($m in 'pyinstaller', 'webview') {
    python -c "import $m" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Error "缺少 Python 模块: $m  (pip install $m)"; exit 1 }
}

# 检查 config.json
$cfg = Join-Path $src 'config.json'
if (-not (Test-Path $cfg)) {
    Write-Host "==> 未找到 config.json，从模板复制"
    Copy-Item (Join-Path $repo 'config.example.json') $cfg
}

Push-Location $src
try {
    Write-Host "==> PyInstaller 打包中..."
    python -m PyInstaller --noconfirm --onedir --windowed ^
        --icon tela.ico ^
        --name telaStudio ^
        --add-data "server.py;." ^
        --add-data "index.html;." ^
        --add-data "tela.ico;." ^
        --add-data "config.json;." ^
        --hidden-import server ^
        app.py
    if ($LASTEXITCODE -ne 0) { Write-Error "打包失败"; exit 1 }

    $dist = Join-Path $src 'dist\telaStudio'
    $size = [math]::Round((Get-ChildItem $dist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
    Write-Host "==> 完成: $dist  ($size MB)"

    # 打 zip
    $zip = Join-Path $repo 'telaStudio_v1.zip'
    if (Test-Path $zip) { Remove-Item $zip -Force }
    Compress-Archive -Path $dist -DestinationPath $zip -CompressionLevel Optimal
    $zsize = [math]::Round((Get-Item $zip).Length / 1MB, 1)
    Write-Host "==> zip: $zip  ($zsize MB)"
}
finally {
    Pop-Location
}
