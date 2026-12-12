# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
# Run in Windows PowerShell on the desktop, beside Setup.exe. Both the
# installation and its shortcut go under a new folder for this test alone.
param([Parameter(Mandatory)][string]$Destination)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path .\Setup.exe).Path)
$type = $assembly.GetType('Setup', $true)
$private = [Reflection.BindingFlags]'Instance,NonPublic'
$constructor = $type.GetConstructor($private, $null, [type[]]@([string], [string]), $null)
$root = (New-Item $Destination -ItemType Directory).FullName
$menu = (New-Item (Join-Path $root 'Test Start menu') -ItemType Directory).FullName
$shortcut = Join-Path $menu 'DAHungarianTutor.lnk'

function Test-InstallWindow([bool]$Cancel) {
    $form = $constructor.Invoke(@($root, $menu))
    $action = $type.GetField('action', $private).GetValue($form)
    $message = $type.GetField('message', $private).GetValue($form)
    $worker = $type.GetField('worker', $private).GetValue($form)
    $timer = New-Object System.Windows.Forms.Timer
    $timer.Interval = 100
    $deadline = [DateTime]::UtcNow.AddMinutes(4)
    $timer.add_Tick({
        if (-not $worker.IsBusy -or [DateTime]::UtcNow -gt $deadline) {
            $form.Close()
        }
    })
    $form.add_Shown({
        $action.PerformClick()
        if ($Cancel) { $form.Close() }
        $timer.Start()
    })
    try {
        $null = $form.ShowDialog()
        if ($worker.IsBusy) { throw 'Installation did not finish in time' }
        if ($Cancel) {
            if (Test-Path $shortcut) { throw 'Cancelled setup created a shortcut' }
            if (Test-Path (Join-Path $root 'DAHungarianTutor\*')) {
                throw 'Cancelled setup left a partial installation'
            }
        } elseif (-not $message.Text.StartsWith('Ready.')) {
            throw $message.Text
        }
    } finally {
        $timer.Dispose()
        $form.Dispose()
    }
}

Test-InstallWindow $true
Test-InstallWindow $false
if (-not (Test-Path $shortcut)) { throw 'Missing shortcut' }
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
if ($link.Arguments -ne '-I -m dateacher' -or
    $link.TargetPath -ne (Join-Path $link.WorkingDirectory 'pythonw.exe') -or
    -not (Test-Path $link.TargetPath)) { throw 'Incorrect shortcut' }
& (Join-Path $link.WorkingDirectory 'python.exe') -I -m dateacher --version
if ($LASTEXITCODE) { throw 'Could not run the installed application' }
Write-Output 'Cancellation, installation, shortcut and private Python runtime passed.'
