# Render every slide of docs/pitch/deck.pptx to docs/pitch/render/slide-NN.png with PowerPoint.
# Usage (project root): powershell -ExecutionPolicy Bypass -File docs/pitch/render.ps1
$ErrorActionPreference = "Stop"
$deck = (Resolve-Path "$PSScriptRoot\deck.pptx").Path
$out = Join-Path $PSScriptRoot "render"
New-Item -ItemType Directory -Force $out | Out-Null
Get-ChildItem $out -Filter "slide-*.png" | Remove-Item -Force
$app = New-Object -ComObject PowerPoint.Application
try {
    $pres = $app.Presentations.Open($deck, $true, $false, $false)
    foreach ($s in $pres.Slides) {
        $name = "slide-{0:D2}.png" -f $s.SlideIndex
        $s.Export((Join-Path $out $name), "PNG", 1600, 900)
    }
    $pres.Close()
} finally {
    $app.Quit()
    [System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) | Out-Null
}
Get-ChildItem $out -Filter "slide-*.png" | ForEach-Object { $_.FullName }
