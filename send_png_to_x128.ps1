<#
.SYNOPSIS
    Converts a PNG image to Commodore 128 multicolor bitmap BASIC 7.0 commands
    and streams them over the RS-232/COM port of VICE x128 to render on screen.

.PARAMETER PngPath
    Path to the PNG image to convert and render (defaults to .\baboon.png if omitted).

.PARAMETER ViceRoot
    Root directory of the VICE installation containing bin\x128.exe and bin\petcat.exe.
    Defaults to E:\Emu\GTK3VICE-3.10-win64.

.PARAMETER ComPort
    Optional host COM port to write to (e.g. COM3). Requires a paired virtual COM port
    (such as com0com) connected to -ViceComPort (e.g. COM4), or a physical cable.
    When omitted, uses VICE's built-in TCP RS-232 loopback socket (127.0.0.1:<TcpPort>)
    with raw byte streaming (+rsdev1ip232), requiring no virtual COM driver.

.PARAMETER ViceComPort
    COM port assigned to VICE's -rsdev1 when using -ComPort (defaults to -ComPort if omitted).

.PARAMETER TcpPort
    TCP loopback port used when -ComPort is not specified (default: 25232).

.PARAMETER BaudRate
    RS-232 baud rate matching C128 KERNAL OPEN control byte: 300, 1200, or 2400 (default: 1200).

.PARAMETER Palette
    VIC-II color palette: 'vice-default' (exact VICE 3.10 default colors), a .vpl name
    under <ViceRoot>\C128 (e.g. 'colodore', 'pepto-pal'), or a full path to a .vpl file.

.PARAMETER Aspect
    Resize mode: 'fit' (preserve aspect ratio), 'crop' (fill screen), or 'stretch'.

.PARAMETER Dither
    Dithering mode: 'none' (cleanest, fewest BASIC commands), 'bayer', or 'floyd'.

.PARAMETER DitherStrength
    Dither strength from 0.0 to 1.0 (default: 0.25).

.PARAMETER Background
    Global multicolor background VIC-II color index (0-15) or 'auto' (default: 'auto').

.PARAMETER OptimizeDraw
    Command optimization mode: 'full' (base fill + painter's rectangle cover) or 'fast'.

.PARAMETER NoWarp
    Disable VICE warp mode during rendering (by default warp is enabled for much faster drawing).

.PARAMETER PreviewPath
    Optional path to save a simulated C128 multicolor preview PNG.

.PARAMETER OutputCommandsPath
    Optional path to keep the generated C128 BASIC 7.0 command stream text file.

.PARAMETER ExitScreenshotPath
    Optional path to save a VICE VIC-II screenshot on exit (used with -TimeoutSeconds).

.PARAMETER TimeoutSeconds
    Optional timeout to automatically close VICE after rendering finishes (0 = keep open).

.PARAMETER PythonPath
    Python executable path (default: python).

.EXAMPLE
    .\send_png_to_x128.ps1 .\baboon.png

.EXAMPLE
    .\send_png_to_x128.ps1 .\baboon.png -ViceRoot "C:\VICE\GTK3VICE-3.10-win64" -Dither bayer

.EXAMPLE
    .\send_png_to_x128.ps1 .\baboon.png -ComPort COM3 -ViceComPort COM4 -BaudRate 1200
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$PngPath = ".\baboon.png",

    [string]$ViceRoot = "E:\Emu\GTK3VICE-3.10-win64",

    [string]$ComPort = "",
    [string]$ViceComPort = "",
    [int]$TcpPort = 25232,

    [ValidateSet(300, 1200, 2400)]
    [int]$BaudRate = 1200,

    [string]$Palette = "pepto-pal",

    [ValidateSet("fit", "crop", "stretch")]
    [string]$Aspect = "fit",

    [ValidateSet("none", "bayer", "floyd")]
    [string]$Dither = "none",

    [ValidateRange(0.0, 1.0)]
    [double]$DitherStrength = 0.25,

    [string]$Background = "auto",

    [ValidateSet("full", "fast")]
    [string]$OptimizeDraw = "full",

    [switch]$NoWarp,
    [string]$PreviewPath = "",
    [string]$OutputCommandsPath = "",
    [string]$ExitScreenshotPath = "",
    [int]$HoldAfterRenderSeconds = 0,
    [string]$PythonPath = "python"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConverterPy = Join-Path $ScriptDir "png_to_c128_basic.py"
$ReceiverBas = Join-Path $ScriptDir "receiver.bas"

$X128Exe = Join-Path $ViceRoot "bin\x128.exe"
$PetcatExe = Join-Path $ViceRoot "bin\petcat.exe"

if (-not (Test-Path -LiteralPath $PngPath)) {
    throw "PNG image not found: $PngPath"
}
$PngFull = (Resolve-Path -LiteralPath $PngPath).Path

if (-not (Test-Path -LiteralPath $X128Exe)) {
    throw "VICE x128.exe not found at: $X128Exe (set -ViceRoot to your VICE folder)"
}
if (-not (Test-Path -LiteralPath $PetcatExe)) {
    throw "VICE petcat.exe not found at: $PetcatExe (set -ViceRoot to your VICE folder)"
}
if (-not (Test-Path -LiteralPath $ConverterPy)) {
    throw "Converter script not found: $ConverterPy"
}
if (-not (Test-Path -LiteralPath $ReceiverBas)) {
    throw "C128 BASIC receiver source not found: $ReceiverBas"
}

$BaudControlMap = @{
    300  = 6
    1200 = 8
    2400 = 10
}
$C128BaudByte = $BaudControlMap[$BaudRate]

$TempDir = Join-Path ([System.IO.Path]::GetTempPath()) ("vice_x128_png_" + [System.Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $TempDir -Force | Out-Null

$Listener = $null
$TcpClient = $null
$SerialPort = $null
$ViceProc = $null

try {
    # 1. Convert PNG to optimized C128 BASIC 7.0 multicolor bitmap commands
    $CmdFile = if ($OutputCommandsPath) { $OutputCommandsPath } else { Join-Path $TempDir "commands.bas" }
    $PyArgs = @(
        $ConverterPy,
        $PngFull,
        "-o", $CmdFile,
        "--palette", $Palette,
        "--vice-root", $ViceRoot,
        "--aspect", $Aspect,
        "--dither", $Dither,
        "--dither-strength", $DitherStrength.ToString([System.Globalization.CultureInfo]::InvariantCulture),
        "--bg", $Background,
        "--optimize-draw", $OptimizeDraw
    )
    if ($PreviewPath) {
        $PyArgs += @("--preview", $PreviewPath)
    }

    Write-Host "[1/4] Converting PNG to C128 BASIC 7.0 multicolor commands..." -ForegroundColor Cyan
    & $PythonPath @PyArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Python converter failed with exit code $LASTEXITCODE"
    }

    $Commands = [System.IO.File]::ReadAllLines($CmdFile, [System.Text.Encoding]::ASCII) |
        Where-Object { $_ -ne "" }
    $TotalCmds = $Commands.Count

    # 2. Tokenize the C128 BASIC 7.0 RS-232 receiver for the selected baud rate
    Write-Host "[2/4] Building C128 BASIC 7.0 RS-232 receiver ($BaudRate baud)..." -ForegroundColor Cyan
    $PatchedBas = Join-Path $TempDir "receiver_run.bas"
    $ReceiverPrg = Join-Path $TempDir "receiver.prg"
    $BasText = Get-Content -LiteralPath $ReceiverBas -Raw
    $BasText = [System.Text.RegularExpressions.Regex]::Replace($BasText, "(?m)^20 b=\d+", "20 b=$C128BaudByte")
    [System.IO.File]::WriteAllText($PatchedBas, $BasText, [System.Text.Encoding]::ASCII)

    & $PetcatExe -w70 -o $ReceiverPrg -- $PatchedBas
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ReceiverPrg)) {
        throw "petcat failed to tokenize $PatchedBas"
    }

    # 3. Prepare host side of RS-232/COM connection BEFORE launching x128
    $UseComPort = -not [string]::IsNullOrWhiteSpace($ComPort)
    if ($UseComPort) {
        $ViceDev = if ($ViceComPort) { $ViceComPort } else { $ComPort }
        $RsDevArg = $ViceDev
        Write-Host "[3/4] Opening host COM port $ComPort (VICE rsdev1=$ViceDev, $BaudRate 8N1)..." -ForegroundColor Cyan
        $SerialPort = [System.IO.Ports.SerialPort]::new($ComPort, $BaudRate, [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
        $SerialPort.ReadTimeout = 30000
        $SerialPort.WriteTimeout = 10000
        $SerialPort.DtrEnable = $true
        $SerialPort.RtsEnable = $true
        $SerialPort.Open()
        $SerialPort.DiscardInBuffer()
        $SerialPort.DiscardOutBuffer()
    } else {
        $RsDevArg = "127.0.0.1:$TcpPort"
        Write-Host "[3/4] Starting TCP RS-232 endpoint on $RsDevArg ($BaudRate baud, raw byte stream)..." -ForegroundColor Cyan
        $Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $TcpPort)
        $Listener.Start()
    }

    # Resolve optional external .vpl palette so VICE matches the converter exactly
    $ViceArgs = @(
        "-default",
        "+sound",
        "-40col",
        "-autostartprgmode", "1",
        "-userportdevice", "modem",
        "-rsuserdev", "0",
        "-rsuserbaud", $BaudRate.ToString(),
        "-rsdev1", $RsDevArg,
        "+rsdev1ip232"
    )
    if ($UseComPort) {
        $ViceArgs += @("-rsdev1baud", $BaudRate.ToString())
    }
    if (-not $NoWarp) {
        $ViceArgs += "-warp"
    }
    if ($Palette.ToLower() -notin @("vice-default", "default", "vice310")) {
        $Candidate = if (Test-Path -LiteralPath $Palette) {
            (Resolve-Path -LiteralPath $Palette).Path
        } else {
            $VplName = if ($Palette.ToLower().EndsWith(".vpl")) { $Palette } else { "$Palette.vpl" }
            $Found = $null
            foreach ($Sub in @("C128", "C64")) {
                $Try = Join-Path (Join-Path $ViceRoot $Sub) $VplName
                if (Test-Path -LiteralPath $Try) { $Found = $Try; break }
            }
            $Found
        }
        if ($Candidate) {
            $ViceArgs += @("-VICIIextpal", "-VICIIpalette", $Candidate)
        }
    }
    if ($ExitScreenshotPath) {
        $ExitShotDir = Split-Path -Parent $ExitScreenshotPath
        if ($ExitShotDir -and -not (Test-Path -LiteralPath $ExitShotDir)) {
            New-Item -ItemType Directory -Path $ExitShotDir -Force | Out-Null
        }
        $ViceArgs += @("+confirmonexit", "-exitscreenshotvicii", $ExitScreenshotPath)
    } elseif ($HoldAfterRenderSeconds -gt 0) {
        $ViceArgs += "+confirmonexit"
    }
    $ViceArgs += @("-autostart", $ReceiverPrg)

    Write-Host "[4/4] Launching VICE x128: $X128Exe" -ForegroundColor Cyan
    $ViceProc = Start-Process -FilePath $X128Exe -ArgumentList $ViceArgs -PassThru

    # Obtain bidirectional stream
    $Stream = $null
    if ($UseComPort) {
        $Stream = $SerialPort.BaseStream
    } else {
        $AcceptTask = $Listener.AcceptTcpClientAsync()
        if (-not $AcceptTask.Wait(20000)) {
            throw "Timed out waiting for VICE x128 to connect to $RsDevArg"
        }
        $TcpClient = $AcceptTask.Result
        $TcpClient.NoDelay = $true
        $Stream = $TcpClient.GetStream()
        $Stream.ReadTimeout = 30000
        $Stream.WriteTimeout = 10000
    }

    # Wait for C128 receiver ready byte ("R" = 0x52)
    Write-Host "Waiting for C128 BASIC receiver ready signal..." -ForegroundColor Yellow
    $ReadyByte = $Stream.ReadByte()
    if ($ReadyByte -lt 0) {
        throw "RS-232 stream closed before C128 receiver became ready."
    }
    if (($ReadyByte -band 0x7F) -ne 0x52) {
        Write-Warning ("Unexpected ready byte 0x{0:X2} (continuing anyway)" -f $ReadyByte)
    } else {
        Write-Host "C128 ready! Syncing RS-232 link and streaming $TotalCmds BASIC 7.0 commands..." -ForegroundColor Green
    }

    # Send one dummy warmup line to absorb VICE rsuser's first-byte 1-bit shift after open
    $SyncBytes = [System.Text.Encoding]::ASCII.GetBytes("Z`r")
    $Stream.Write($SyncBytes, 0, $SyncBytes.Length)
    $Stream.Flush()
    $SyncAck = $Stream.ReadByte()
    if ($SyncAck -lt 0) {
        throw "RS-232 stream closed during initial sync handshake."
    }

    $Sw = [System.Diagnostics.Stopwatch]::StartNew()
    $BytesSent = 0L
    $ReportEvery = [Math]::Max(50, [int]($TotalCmds / 40))

    for ($i = 0; $i -lt $TotalCmds; $i++) {
        $LineBytes = [System.Text.Encoding]::ASCII.GetBytes($Commands[$i] + "`r")
        $Stream.Write($LineBytes, 0, $LineBytes.Length)
        $Stream.Flush()
        $BytesSent += $LineBytes.Length

        # Strict half-duplex per-line ACK eliminates C128 soft-UART RX/TX collisions
        $Ack = $Stream.ReadByte()
        if ($Ack -lt 0) {
            throw "RS-232 stream closed by VICE at command $($i + 1)/$TotalCmds ($($Commands[$i]))."
        }

        if ((($i + 1) % $ReportEvery -eq 0) -or ($i + 1 -eq $TotalCmds)) {
            $Pct = 100.0 * ($i + 1) / $TotalCmds
            $Elapsed = [Math]::Max(0.001, $Sw.Elapsed.TotalSeconds)
            $Rate = ($i + 1) / $Elapsed
            $Eta = if ($Rate -gt 0) { ($TotalCmds - ($i + 1)) / $Rate } else { 0 }
            Write-Host ("  [{0,5:F1}%] {1}/{2} cmds  {3:F1} KiB  {4:F0} cmd/s  ETA {5:F0}s" -f `
                $Pct, ($i + 1), $TotalCmds, ($BytesSent / 1024.0), $Rate, $Eta)
        }
    }

    $Sw.Stop()
    Write-Host ("Done! Sent {0} commands ({1:F1} KiB) in {2:F1}s." -f $TotalCmds, ($BytesSent / 1024.0), $Sw.Elapsed.TotalSeconds) -ForegroundColor Green

    if ($HoldAfterRenderSeconds -gt 0) {
        Write-Host "Holding VICE open for $HoldAfterRenderSeconds second(s)..."
        Start-Sleep -Seconds $HoldAfterRenderSeconds
        if ($ViceProc -and -not $ViceProc.HasExited) {
            $null = $ViceProc.CloseMainWindow()
            if (-not $ViceProc.WaitForExit(5000)) {
                $ViceProc.Kill()
            }
        }
    } elseif ($ExitScreenshotPath) {
        Start-Sleep -Milliseconds 800
        if ($ViceProc -and -not $ViceProc.HasExited) {
            $null = $ViceProc.CloseMainWindow()
            if (-not $ViceProc.WaitForExit(5000)) {
                $ViceProc.Kill()
            }
        }
    } else {
        Write-Host "The rendered image is now displayed in VICE x128. Close the emulator window when finished." -ForegroundColor Cyan
        if ($ViceProc -and -not $ViceProc.HasExited) {
            $ViceProc.WaitForExit()
        }
    }
}
finally {
    if ($TcpClient) { $TcpClient.Dispose() }
    if ($Listener) { $Listener.Stop() }
    if ($SerialPort) {
        if ($SerialPort.IsOpen) { $SerialPort.Close() }
        $SerialPort.Dispose()
    }
    if (Test-Path -LiteralPath $TempDir) {
        Remove-Item -LiteralPath $TempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
