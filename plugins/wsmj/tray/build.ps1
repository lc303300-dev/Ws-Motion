$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root 'releases'
$null = New-Item -ItemType Directory -Path $dist -Force
$target = Join-Path $dist 'WsMJ.Tray.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'

# Draw a high-contrast W and a gold dot at each Windows icon size.
Add-Type -AssemblyName System.Drawing
$ico = Join-Path $dist 'WsMJ.ico'
$sizes = 16,20,24,32,40,48,64,128
$writer = [IO.BinaryWriter]::new([IO.File]::Create($ico))
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    $frames = @()
    foreach ($size in $sizes) {
        $image = [Drawing.Bitmap]::new($size, $size)
        $g = [Drawing.Graphics]::FromImage($image)
        $g.SmoothingMode = 'AntiAlias'
        $g.ScaleTransform($size / 64.0, $size / 64.0)
        $g.FillEllipse([Drawing.Brushes]::MidnightBlue, 0, 0, 64, 64)
        $pen = [Drawing.Pen]::new([Drawing.Color]::White, 6.5)
        $pen.LineJoin = 'Round'
        $pen.StartCap = $pen.EndCap = 'Round'
        $g.DrawLines($pen, [Drawing.Point[]]@([Drawing.Point]::new(12,22), [Drawing.Point]::new(22,46),
            [Drawing.Point]::new(32,25), [Drawing.Point]::new(42,46), [Drawing.Point]::new(51,25)))
        $g.FillEllipse([Drawing.Brushes]::Gold, 42, 5, 14, 14)
        $buffer = [IO.MemoryStream]::new()
        $image.Save($buffer,[Drawing.Imaging.ImageFormat]::Png)
        $frames += ,$buffer.ToArray()
        $writer.Write([byte]$size)
        $writer.Write([byte]$size)
        $writer.Write([uint16]0)
        $writer.Write([uint16]1)
        $writer.Write([uint16]32)
        $writer.Write([uint32]$buffer.Length)
        $writer.Write([uint32]$offset)
        $offset += $buffer.Length
        $buffer.Dispose()
        $pen.Dispose()
        $g.Dispose()
        $image.Dispose()
    }
    foreach ($frame in $frames) { $writer.Write([byte[]]$frame) }
} finally { $writer.Dispose() }
& $compiler /nologo /target:winexe /optimize+ /codepage:65001 /r:System.Management.dll "/win32icon:$ico" "/out:$target" "$PSScriptRoot\Browser.cs" "$PSScriptRoot\Tray.cs" "$PSScriptRoot\Workspace.cs" "$PSScriptRoot\CloseButton.cs"
if ($LASTEXITCODE -ne 0) { throw 'WsMJ.Tray build failed' }
Get-Item -LiteralPath $target | Select-Object FullName,Length
