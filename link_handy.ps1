# Points Handy's own shortcuts (taskbar, Start menu, Desktop) at "Handy × Claude.cmd", so opening Handy
# also opens the bridge. -Undo points them back at handy.exe. Run elevated (two of them are all-users).
# Re-run after a Handy update: its installer may restore the original shortcuts.
param([switch]$Undo)
$cmd = Join-Path $PSScriptRoot 'Handy × Claude.cmd'
$exe = "$env:LOCALAPPDATA\Handy\handy.exe"
$sh = New-Object -ComObject WScript.Shell
$links = @(
    "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\Handy.lnk",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Handy.lnk",
    "C:\Users\Public\Desktop\Handy.lnk",
    "C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Handy\Handy.lnk"
)
foreach ($p in $links | Where-Object { Test-Path -LiteralPath $_ }) {
    $s = $sh.CreateShortcut($p)
    if ($Undo) { $s.TargetPath = $exe; $s.WorkingDirectory = Split-Path $exe; $s.WindowStyle = 1 }
    else { $s.TargetPath = $cmd; $s.WorkingDirectory = $PSScriptRoot; $s.WindowStyle = 7 }  # 7 = minimized, no cmd flash
    $s.IconLocation = "$exe,0"
    $s.Save()
    "✓ $p -> $($s.TargetPath)"
}
