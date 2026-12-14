#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Write the B760H Debian image (out\b760h-sdcard.img) to a microSD card, with safety checks.

.DESCRIPTION
    ALL DATA ON THE SELECTED DISK IS DESTROYED. The script refuses system/boot disks, non-removable
    bus types and disks larger than 256 GB, shows what it found, and asks you to retype the disk
    number. After writing, Windows may offer to "format" the card: always click Cancel (the card
    holds an ext4 partition that Windows cannot read).

.EXAMPLE
    Get-Disk                                   # find the card's disk number first
    .\scripts\windows\write-sdcard.ps1 -DiskNumber 1 -Image .\out\b760h-sdcard.img
#>
param(
    [Parameter(Mandatory = $true)][int]$DiskNumber,
    [Parameter(Mandatory = $true)][string]$Image,
    [switch]$Verify
)
$ErrorActionPreference = 'Stop'

$imagePath = (Resolve-Path -LiteralPath $Image).Path
$imageSize = (Get-Item -LiteralPath $imagePath).Length
$disk = Get-Disk -Number $DiskNumber

if ($disk.IsBoot -or $disk.IsSystem) { throw "Disk $DiskNumber is a boot/system disk. Refusing." }
if ($disk.BusType -notin @('USB', 'SD', 'MMC')) { throw "Disk $DiskNumber bus type is '$($disk.BusType)', not USB/SD/MMC. Refusing." }
if ($disk.Size -gt 256GB) { throw "Disk $DiskNumber is larger than 256 GB; this does not look like a microSD card. Refusing." }
if ($imageSize -gt $disk.Size) { throw "Image ($imageSize bytes) is larger than the disk ($($disk.Size) bytes)." }

$letters = (Get-Partition -DiskNumber $DiskNumber -ErrorAction SilentlyContinue |
    Where-Object DriveLetter | ForEach-Object { "$($_.DriveLetter):" }) -join ', '
Write-Host ""
Write-Host "Target disk : #$DiskNumber $($disk.FriendlyName) ($([math]::Round($disk.Size / 1GB, 1)) GB, $($disk.BusType))" -ForegroundColor Yellow
Write-Host "Drive letters: $(if ($letters) { $letters } else { '(none)' })" -ForegroundColor Yellow
Write-Host "Image       : $imagePath ($([math]::Round($imageSize / 1MB)) MB)"
Write-Host ""
Write-Host "EVERYTHING ON DISK #$DiskNumber WILL BE ERASED." -ForegroundColor Red
$answer = Read-Host "Retype the disk number to continue"
if ($answer -ne "$DiskNumber") { Write-Host "Aborted."; exit 1 }

Write-Host "Removing existing partitions..."
Clear-Disk -Number $DiskNumber -RemoveData -RemoveOEM -Confirm:$false
Start-Sleep -Seconds 2

$chunk = 4MB
$buffer = New-Object byte[] $chunk
$src = [System.IO.File]::OpenRead($imagePath)
$dst = New-Object System.IO.FileStream("\\.\PhysicalDrive$DiskNumber", [System.IO.FileMode]::Open,
    [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::ReadWrite, $chunk, [System.IO.FileOptions]::WriteThrough)
try {
    $done = 0L
    $sha = [System.Security.Cryptography.SHA256]::Create()
    while (($read = $src.Read($buffer, 0, $chunk)) -gt 0) {
        $len = $read
        if ($len % 512 -ne 0) {
            # raw disk writes must be sector aligned: zero-pad the final block
            $len = [int]([math]::Ceiling($len / 512) * 512)
            [Array]::Clear($buffer, $read, $len - $read)
        }
        $dst.Write($buffer, 0, $len)
        [void]$sha.TransformBlock($buffer, 0, $read, $null, 0)
        $done += $read
        Write-Progress -Activity "Writing $([IO.Path]::GetFileName($imagePath))" -Status "$([math]::Round($done / 1MB)) / $([math]::Round($imageSize / 1MB)) MB" -PercentComplete ($done * 100 / $imageSize)
    }
    $dst.Flush()
    [void]$sha.TransformFinalBlock((New-Object byte[] 0), 0, 0)
    $written = -join ($sha.Hash | ForEach-Object { $_.ToString('x2') })
} finally {
    $src.Dispose(); $dst.Dispose()
}
Write-Progress -Activity "Writing" -Completed
Write-Host "Written $done bytes, sha256 $written" -ForegroundColor Green

if ($Verify) {
    Write-Host "Verifying..."
    $rd = New-Object System.IO.FileStream("\\.\PhysicalDrive$DiskNumber", [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite, $chunk)
    try {
        $sha2 = [System.Security.Cryptography.SHA256]::Create()
        $left = $imageSize
        while ($left -gt 0) {
            $want = [int][math]::Min([long]$chunk, [long]([math]::Ceiling($left / 512) * 512))
            $got = $rd.Read($buffer, 0, $want)
            $use = [int][math]::Min([long]$got, [long]$left)  # [long]: images > 2 GiB overflow Min(int,int)
            [void]$sha2.TransformBlock($buffer, 0, $use, $null, 0)
            $left -= $use
            if ($got -le 0) { throw "short read while verifying" }
        }
        [void]$sha2.TransformFinalBlock((New-Object byte[] 0), 0, 0)
        $readHash = -join ($sha2.Hash | ForEach-Object { $_.ToString('x2') })
    } finally { $rd.Dispose() }
    if ($readHash -ne $written) { throw "VERIFY FAILED: card content differs ($readHash)" }
    Write-Host "Verify OK" -ForegroundColor Green
}
Update-Disk -Number $DiskNumber -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "Done. If Windows asks to format the card: click CANCEL. Eject the card and insert it into the B760H."
