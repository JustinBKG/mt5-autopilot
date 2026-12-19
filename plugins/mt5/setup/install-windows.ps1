# Sets up the mt5 plugin on Windows: MetaTrader 5 (if no MT5 is installed yet), and the plugin's own
# Python with MetaQuotes' MetaTrader5 package, in %LOCALAPPDATA%\mt5-autopilot. It does not touch
# any other Python. Safe to run again: it skips what is there.
#
#   powershell -ExecutionPolicy Bypass -File install-windows.ps1
$ErrorActionPreference = 'Stop'
# Started from PowerShell 7 (or a program it started), Windows PowerShell inherits a module path that
# breaks its own commands (Get-FileHash, Get-AuthenticodeSignature): use its own.
if ($PSVersionTable.PSVersion.Major -le 5) { $env:PSModulePath = "$PSHOME\Modules;$env:ProgramFiles\WindowsPowerShell\Modules" }
$ProgressPreference = 'SilentlyContinue'   # downloads are many times slower with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Mt5Url = 'https://download.mql5.com/cdn/web/metaquotes.software.corp/mt5/mt5setup.exe'
# Python as the PSF's NuGet package: a plain folder with pip, no installer. The hash is NuGet's
# published one for this version (the same as in install-ubuntu.sh).
$PyVersion = '3.12.10'
$PyHash = '0eb85c2dfccccf1b17352de4c397f69194035b7d37149eacc16f1147d93de3b8'
$Dest = Join-Path $env:LOCALAPPDATA 'mt5-autopilot'
$Python = Join-Path $Dest 'python\python.exe'

function Step($text) { Write-Host "`n==> $text" }

# Any broker's MT5 will do: they register themselves as installed programs.
function Find-Mt5 {
  $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
          'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
          'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
  $folders = @(Get-ItemProperty $keys -ErrorAction SilentlyContinue | ForEach-Object { $_.PSObject.Properties['InstallLocation'] } | Where-Object { $_ -and $_.Value } | ForEach-Object { $_.Value.Trim('"') })
  $folders += @(Get-ChildItem $env:ProgramFiles -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
  foreach ($folder in $folders) {
    $exe = Join-Path $folder 'terminal64.exe' -ErrorAction SilentlyContinue
    if ($exe -and (Test-Path -LiteralPath $exe)) { return $exe }
  }
}

if (-not [Environment]::Is64BitOperatingSystem) { throw 'MetaTrader 5 needs 64-bit Windows.' }
$work = Join-Path ([IO.Path]::GetTempPath()) ('mt5-setup-' + [Guid]::NewGuid())
New-Item -ItemType Directory $work, $Dest -Force | Out-Null
try {
  Step 'MetaTrader 5'
  $terminal = Find-Mt5
  if (-not $terminal) {
    $setup = Join-Path $work 'mt5setup.exe'
    Invoke-WebRequest -UseBasicParsing $Mt5Url -OutFile $setup
    $sign = Get-AuthenticodeSignature $setup
    if ($sign.Status -ne 'Valid' -or $sign.SignerCertificate.Subject -notmatch 'MetaQuotes') { throw "The MT5 installer is not signed by MetaQuotes ($($sign.Status)): not run." }
    Write-Host 'Installing (Windows may ask for permission)...'
    Start-Process $setup -ArgumentList '/auto'
    for ($i = 0; $i -lt 120 -and -not $terminal; $i++) { Start-Sleep 5; $terminal = Find-Mt5 }
    if (-not $terminal) { throw 'MetaTrader 5 did not install. Install it from your broker''s website, then run this again.' }
  }
  Write-Host "MT5: $terminal"

  Step "Python $PyVersion (the plugin's own)"
  if (-not (Test-Path $Python)) {
    $package = Join-Path $work 'python.zip'
    Invoke-WebRequest -UseBasicParsing "https://www.nuget.org/api/v2/package/python/$PyVersion" -OutFile $package
    if ((Get-FileHash $package -Algorithm SHA256).Hash -ne $PyHash) { throw 'The Python download is not the expected file: not used.' }
    Expand-Archive $package (Join-Path $work 'python')
    $target = Join-Path $Dest 'python'
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }   # half unpacked by an earlier run
    Move-Item (Join-Path $work 'python\tools') $target
  }
  Write-Host "Python: $Python"

  Step 'MetaTrader5 package'
  & $Python -m pip install --disable-pip-version-check --no-warn-script-location --no-cache-dir --upgrade MetaTrader5
  if ($LASTEXITCODE) { throw 'pip could not install the MetaTrader5 package (see above).' }
  & $Python -c "import MetaTrader5 as m; print('MetaTrader5', m.__version__)"
  if ($LASTEXITCODE) { throw 'The MetaTrader5 package does not load (see above).' }

  Step 'The mt5 command'
  & $Python (Join-Path $PSScriptRoot '..\scripts\mt5_windows.py') link
  if ($LASTEXITCODE) { throw 'The mt5 command could not be created (see above).' }
} finally {
  Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue
}
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Write-Host "`nNOTE: trading from Claude also needs Git for Windows (Claude Code uses it to ask before each trade):"
  Write-Host 'https://git-scm.com/downloads/win'
}
Write-Host @'

Done.
Next:
  1. In a NEW terminal, choose the trade account MT5 uses (a DEMO account to start):
       mt5 login
  2. If Claude Code is open, restart it (/exit, then claude), then type:  /mt5:status
'@
