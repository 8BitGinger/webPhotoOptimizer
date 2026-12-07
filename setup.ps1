# Started by launch_gui.bat when Python or a package is missing.
# Asks before installing anything, then starts the GUI.

$PythonVersion = '3.13.17'  # the version offered when there is no suitable Python

Set-Location -LiteralPath $PSScriptRoot

function Confirm-Step($question) {
    return (Read-Host "$question [Y/N]").Trim() -match '^(y|yes)$'
}

function Test-Python($command) {
    # Runs check_setup.py (its exit codes are explained there). Returns $null if this Python can't be used.
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) { return $null }
    $missing = @(& $command check_setup.py 2>$null)
    $code = $LASTEXITCODE
    if ($code -notin 0, 3, 4) { return $null }
    $exe = & $command -c "import sys; print(sys.executable)"
    return [pscustomobject]@{ Exe = $exe; Code = $code; Missing = $missing }
}

function Find-Python {
    $folder = 'Python' + ($PythonVersion.Split('.')[0..1] -join '')
    foreach ($command in 'python', 'py', "$env:LOCALAPPDATA\Programs\Python\$folder\python.exe") {
        $found = Test-Python $command
        if ($found) { return $found }
    }
}

function Install-Python {
    $name = "python-$PythonVersion-amd64.exe"
    $folder = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid())
    $installer = Join-Path $folder $name
    try {
        New-Item -ItemType Directory $folder -ErrorAction Stop | Out-Null
        Write-Host "Downloading Python $PythonVersion from python.org..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads many times slower
        Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/$name" -OutFile $installer `
            -UseBasicParsing -ErrorAction Stop

        $signature = Get-AuthenticodeSignature -LiteralPath $installer
        if ($signature.Status -ne 'Valid' -or
            $signature.SignerCertificate.Subject -notmatch 'O=Python Software Foundation') {
            throw 'The downloaded installer is not signed by the Python Software Foundation.'
        }

        Write-Host 'Installing Python...'
        # For this user only, so it needs no administrator rights
        $process = Start-Process $installer '/passive InstallAllUsers=0 PrependPath=1 Include_test=0' `
            -Wait -PassThru -ErrorAction Stop
        if ($process.ExitCode -notin 0, 3010) { throw "The Python installer stopped with code $($process.ExitCode)." }
        # This window still has the old PATH
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + $env:Path
    } finally {
        Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host '=== Web Media Optimizer setup ==='
Write-Host ''

$python = Find-Python
if (-not $python) {
    Write-Host "You don't have Python 3.11 or newer (with tkinter), which this app needs."
    if (-not (Confirm-Step "Would you like to install Python $PythonVersion and add it to your PATH?")) {
        Write-Host 'Nothing was installed. You can get Python yourself from https://www.python.org/downloads/'
        exit 1
    }
    try {
        Install-Python
    } catch {
        Write-Host "Could not install Python: $_"
        Write-Host 'You can install it yourself from https://www.python.org/downloads/'
        exit 1
    }
    $python = Find-Python
    if (-not $python) {
        Write-Host "Python was installed but can't be found yet. Restart your computer and run launch_gui.bat again."
        exit 1
    }
    Write-Host ''
}

if ($python.Code -ne 0) {
    Write-Host "Using $($python.Exe)"
    Write-Host "These packages are missing: $($python.Missing -join ', ')"
    if ($python.Code -eq 4) { Write-Host 'The app can start without them, but video, audio or YouTube features may not work.' }
    if (Confirm-Step 'Would you like to install them?') {
        & $python.Exe -m pip install --upgrade --disable-pip-version-check $python.Missing
        $python = Test-Python $python.Exe
        Write-Host ''
        if ($python.Code -ne 0) {
            Write-Host 'Some packages could not be installed; see the messages above.'
            if ($python.Code -eq 4) { Read-Host 'Press Enter to start the app without them' | Out-Null }
        }
    }
    if ($python.Code -notin 0, 4) {
        Write-Host "The app can't start until the missing packages are installed."
        exit 1
    }
}

Write-Host 'Starting...'
# pythonw runs the GUI without a console window
Start-Process (Join-Path (Split-Path $python.Exe) 'pythonw.exe') 'gui.py' -WorkingDirectory $PSScriptRoot
exit 0
