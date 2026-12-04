[CmdletBinding()]
param()

# Delivery entry only. Dot-sourcing defines functions without activating anything.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-GuanlanLaunchContract {
    [pscustomobject]@{
        Root = 'E:\观澜指数估值软件'
        Name = 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9'
        Family = 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9_zc8fxv884wdx6'
        FullName = 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9_1.0.0.0_x64__zc8fxv884wdx6'
        Publisher = 'CN=Guanlan'
        Version = '1.0.0.0'
        Location = 'E:\观澜指数估值软件\商业版终端\desktop\GuanlanDesktop\bin\x64\Release\net10.0-windows10.0.26100.0\win-x64\AppX'
        Title = '观澜指数估值终端'
    }
}

function Assert-GuanlanPlainPath([string]$Path, [bool]$Directory) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if (($item -is [IO.DirectoryInfo]) -ne $Directory) { throw 'INSTALLATION_INVALID' }
    while ($null -ne $item) {
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw 'INSTALLATION_INVALID'
        }
        if ($item -is [IO.DirectoryInfo]) { $item = $item.Parent } else { $item = $item.Directory }
    }
}

function Get-GuanlanRegisteredPackage($Contract) {
    # Current user only. Never enumerate other accounts or register a missing package.
    @(Get-AppxPackage -Name $Contract.Name -ErrorAction Stop)
}

function Read-GuanlanManifest([string]$Path) {
    $settings = New-Object System.Xml.XmlReaderSettings
    $settings.DtdProcessing = [System.Xml.DtdProcessing]::Prohibit
    $settings.XmlResolver = $null
    $settings.MaxCharactersInDocument = 131072
    $reader = [System.Xml.XmlReader]::Create($Path, $settings)
    try {
        $document = New-Object System.Xml.XmlDocument
        $document.XmlResolver = $null
        $document.Load($reader)
        return $document
    } finally { $reader.Dispose() }
}

function Assert-GuanlanInstallation($Contract) {
    $packages = @(Get-GuanlanRegisteredPackage $Contract)
    if ($packages.Count -eq 0) { throw 'INSTALLATION_MISSING' }
    if ($packages.Count -ne 1) { throw 'INSTALLATION_INVALID' }
    $package = $packages[0]
    if ($package.Name -cne $Contract.Name -or
        $package.PackageFamilyName -cne $Contract.Family -or
        $package.PackageFullName -cne $Contract.FullName -or
        $package.Publisher -cne $Contract.Publisher -or
        [string]$package.Version -cne $Contract.Version -or
        [string]$package.Architecture -ine 'X64' -or
        [int]$package.Status -ne 0 -or
        -not [string]::Equals([string]$package.InstallLocation, $Contract.Location, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'INSTALLATION_INVALID'
    }
    Assert-GuanlanPlainPath $Contract.Location $true
    $manifestPath = Join-Path $Contract.Location 'AppxManifest.xml'
    Assert-GuanlanPlainPath $manifestPath $false
    Assert-GuanlanPlainPath (Join-Path $Contract.Location 'GuanlanDesktop.exe') $false
    $manifest = Read-GuanlanManifest $manifestPath
    $ns = New-Object System.Xml.XmlNamespaceManager($manifest.NameTable)
    $ns.AddNamespace('p', 'http://schemas.microsoft.com/appx/manifest/foundation/windows10')
    $identities = $manifest.SelectNodes('/p:Package/p:Identity', $ns)
    $apps = $manifest.SelectNodes('/p:Package/p:Applications/p:Application', $ns)
    if ($identities.Count -ne 1 -or $apps.Count -ne 1) { throw 'INSTALLATION_INVALID' }
    $identity = $identities[0]
    $app = $apps[0]
    if ($identity.GetAttribute('Name') -cne $Contract.Name -or
        $identity.GetAttribute('Publisher') -cne $Contract.Publisher -or
        $identity.GetAttribute('Version') -cne $Contract.Version -or
        $identity.GetAttribute('ProcessorArchitecture') -cne 'x64' -or
        $app.GetAttribute('Id') -cne 'App' -or
        $app.GetAttribute('Executable') -cne 'GuanlanDesktop.exe' -or
        $app.GetAttribute('EntryPoint') -cne 'Windows.FullTrustApplication') {
        throw 'INSTALLATION_INVALID'
    }
}

function Get-GuanlanProcesses($Contract) {
    $expectedExe = Join-Path $Contract.Location 'GuanlanDesktop.exe'
    $launchSession = (Get-Process -Id $PID).SessionId
    foreach ($process in @(Get-Process -Name GuanlanDesktop -ErrorAction SilentlyContinue)) {
        try {
            $process.Refresh()
            if (-not $process.HasExited -and $process.SessionId -eq $launchSession -and [string]::Equals($process.Path, $expectedExe, [StringComparison]::OrdinalIgnoreCase)) {
                $process
            }
        } catch { # A process may exit between enumeration and inspection.
        }
    }
}

function Get-GuanlanReadyWindow($Contract) {
    foreach ($process in @(Get-GuanlanProcesses $Contract)) {
        try {
            if ($process.MainWindowHandle -ne [IntPtr]::Zero -and
                $process.MainWindowTitle -ceq $Contract.Title -and $process.Responding) {
                return $process
            }
        } catch { }
    }
    return $null
}

function Initialize-GuanlanActivationInterop {
    if ('Guanlan.Launcher.Activation' -as [type]) { return }
    # No project evaluation, MSBuild, SDK host, package registration or console child.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace Guanlan.Launcher {
    [ComImport, Guid("2e941141-7f97-4756-ba1d-9decde894a3d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IApplicationActivationManager {
        [PreserveSig] int ActivateApplication([MarshalAs(UnmanagedType.LPWStr)] string appId,
            [MarshalAs(UnmanagedType.LPWStr)] string arguments, uint options, out uint processId);
        [PreserveSig] int ActivateForFile([MarshalAs(UnmanagedType.LPWStr)] string appId,
            IntPtr items, [MarshalAs(UnmanagedType.LPWStr)] string verb, out uint processId);
        [PreserveSig] int ActivateForProtocol([MarshalAs(UnmanagedType.LPWStr)] string appId,
            IntPtr items, out uint processId);
    }
    public static class Activation {
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr window, int command);
        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
        public static void Restore(IntPtr window) {
            if (IsIconic(window) || !IsWindowVisible(window)) ShowWindowAsync(window, 9);
            SetForegroundWindow(window);
        }
        [DllImport("ole32.dll", ExactSpelling = true)]
        static extern int CoCreateInstance(ref Guid classId, IntPtr outer, uint context,
            ref Guid interfaceId, [MarshalAs(UnmanagedType.Interface)] out IApplicationActivationManager manager);
        public static uint Launch(string appId) {
            Guid clsid = new Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C");
            Guid iid = new Guid("2e941141-7f97-4756-ba1d-9decde894a3d");
            IApplicationActivationManager manager;
            // Short-lived launcher: LOCAL_SERVER preserves activation argument lifetime.
            Marshal.ThrowExceptionForHR(CoCreateInstance(ref clsid, IntPtr.Zero, 4, ref iid, out manager));
            try {
                uint processId;
                // AO_NOERRORUI: the GUI wrapper supplies bounded, fixed error messages.
                Marshal.ThrowExceptionForHR(manager.ActivateApplication(appId, null, 2, out processId));
                if (processId == 0) throw new InvalidOperationException("ACTIVATION_FAILED");
                return processId;
            } finally { Marshal.FinalReleaseComObject(manager); }
        }
    }
}
'@
}

function Invoke-GuanlanPackageActivation($Contract) {
    Initialize-GuanlanActivationInterop
    [void][Guanlan.Launcher.Activation]::Launch($Contract.Family + '!App')
}

function Wait-GuanlanPoll { Start-Sleep -Milliseconds 200 }

function Restore-GuanlanWindow($Process) {
    Initialize-GuanlanActivationInterop
    [Guanlan.Launcher.Activation]::Restore($Process.MainWindowHandle)
}

function Invoke-GuanlanLaunchCore {
    $contract = Get-GuanlanLaunchContract
    try { Assert-GuanlanInstallation $contract }
    catch {
        if ($_.Exception.Message -ceq 'INSTALLATION_MISSING') { return 31 }
        return 32
    }
    $ready = Get-GuanlanReadyWindow $contract
    if ($null -ne $ready) { Restore-GuanlanWindow $ready; return 0 }
    # A validated process still initializing is not a reason to create a second UI host.
    if (@(Get-GuanlanProcesses $contract).Count -eq 0) {
        try { Invoke-GuanlanPackageActivation $contract } catch { return 33 }
    }
    for ($attempt = 0; $attempt -lt 75; $attempt++) {
        Wait-GuanlanPoll
        $ready = Get-GuanlanReadyWindow $contract
        if ($null -ne $ready) { Restore-GuanlanWindow $ready; return 0 }
    }
    # Do not kill a potentially late-starting app or any process not owned by this launcher.
    return 34
}

function Invoke-GuanlanLauncher {
    $contract = Get-GuanlanLaunchContract
    if (-not [string]::Equals($PSScriptRoot, $contract.Root, [StringComparison]::OrdinalIgnoreCase)) { return 32 }
    $mutex = $null
    $ownsMutex = $false
    try {
        Assert-GuanlanPlainPath $PSCommandPath $false
        $mutex = New-Object System.Threading.Mutex($false, 'Local\GuanlanDesktop-Launch-v1')
        try { $ownsMutex = $mutex.WaitOne(20000) }
        catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
        if (-not $ownsMutex) { return 35 }
        return (Invoke-GuanlanLaunchCore)
    } catch { return 36 }
    finally {
        if ($ownsMutex) { $mutex.ReleaseMutex() }
        if ($null -ne $mutex) { $mutex.Dispose() }
    }
}

if ($MyInvocation.InvocationName -ne '.') { exit (Invoke-GuanlanLauncher) }
