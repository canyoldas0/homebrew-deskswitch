# Read-only DDC/CI probe: lists monitors, capabilities string and current VCP 0x60 (input source).
# Usage:  powershell -ExecutionPolicy Bypass -File tools\ddc-probe.ps1
#         powershell -ExecutionPolicy Bypass -File tools\ddc-probe.ps1 -Monitor 1 -SetInput 0x0F   (writes! switches input)
param(
    [int]$Monitor = -1,
    [string]$SetInput = "",
    [int]$RoundTrip = 0,      # >0: after N seconds try to switch back from the (now inactive) input
    [uint32]$Back = 0x0F      # input to return to in round-trip mode (DP1)
)

Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class Ddc {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct PHYSICAL_MONITOR { public IntPtr hPhysicalMonitor; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szPhysicalMonitorDescription; }

    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int left, top, right, bottom; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct MONITORINFOEX { public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string szDevice; }

    delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdc, ref RECT rect, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc cb, IntPtr data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFOEX info);
    [DllImport("dxva2.dll")] static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr h, out uint n);
    [DllImport("dxva2.dll")] static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr h, uint n, [Out] PHYSICAL_MONITOR[] arr);
    [DllImport("dxva2.dll")] static extern bool DestroyPhysicalMonitor(IntPtr h);
    [DllImport("dxva2.dll")] static extern bool GetCapabilitiesStringLength(IntPtr h, out uint len);
    [DllImport("dxva2.dll")] static extern bool CapabilitiesRequestAndCapabilitiesReply(IntPtr h, StringBuilder s, uint len);
    [DllImport("dxva2.dll")] static extern bool GetVCPFeatureAndVCPFeatureReply(IntPtr h, byte code, IntPtr type, out uint cur, out uint max);
    [DllImport("dxva2.dll")] static extern bool SetVCPFeature(IntPtr h, byte code, uint value);

    public class Mon { public int Index; public string Device; public string Desc; public string Rect; public IntPtr Handle; }

    public static List<Mon> List() {
        var res = new List<Mon>();
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, (IntPtr hMon, IntPtr hdc, ref RECT r, IntPtr d) => {
            var mi = new MONITORINFOEX(); mi.cbSize = Marshal.SizeOf(typeof(MONITORINFOEX));
            GetMonitorInfo(hMon, ref mi);
            uint n; if (!GetNumberOfPhysicalMonitorsFromHMONITOR(hMon, out n) || n == 0) return true;
            var arr = new PHYSICAL_MONITOR[n];
            if (!GetPhysicalMonitorsFromHMONITOR(hMon, n, arr)) return true;
            foreach (var p in arr) res.Add(new Mon { Index = res.Count, Device = mi.szDevice, Desc = p.szPhysicalMonitorDescription,
                Rect = string.Format("{0},{1} {2}x{3}", r.left, r.top, r.right - r.left, r.bottom - r.top), Handle = p.hPhysicalMonitor });
            return true;
        }, IntPtr.Zero);
        return res;
    }

    public static string Caps(IntPtr h) {
        uint len; if (!GetCapabilitiesStringLength(h, out len)) return "(caps failed: " + Marshal.GetLastWin32Error() + ")";
        var sb = new StringBuilder((int)len);
        return CapabilitiesRequestAndCapabilitiesReply(h, sb, len) ? sb.ToString() : "(caps reply failed)";
    }

    public static string Get(IntPtr h, byte code) {
        uint cur, max;
        return GetVCPFeatureAndVCPFeatureReply(h, code, IntPtr.Zero, out cur, out max)
            ? string.Format("cur=0x{0:X2} ({0}) max=0x{1:X2}", cur, max) : "(read failed)";
    }

    public static bool Set(IntPtr h, byte code, uint v) { return SetVCPFeature(h, code, v); }
    public static void Close(List<Mon> l) { foreach (var m in l) DestroyPhysicalMonitor(m.Handle); }
}
"@

$mons = [Ddc]::List()
try {
    foreach ($m in $mons) {
        if ($Monitor -ge 0 -and $m.Index -ne $Monitor) { continue }
        "=== [$($m.Index)] $($m.Device)  '$($m.Desc)'  @ $($m.Rect)"
        if ($SetInput) {
            $orig = [Ddc]::Get($m.Handle, 0x60)
            $v = [Convert]::ToUInt32($SetInput, 16)
            "before: $orig"
            "SetVCP 0x60 <- 0x{0:X2}: {1}" -f $v, [Ddc]::Set($m.Handle, 0x60, $v)
            if ($RoundTrip) {
                Start-Sleep -Seconds $RoundTrip
                "after ${RoundTrip}s, read from inactive input: " + [Ddc]::Get($m.Handle, 0x60)
                "SetVCP 0x60 <- 0x{0:X2} (back): {1}" -f $Back, [Ddc]::Set($m.Handle, 0x60, $Back)
                Start-Sleep -Seconds 3
                "final: " + [Ddc]::Get($m.Handle, 0x60)
            }
            continue
        }
        "VCP 0x60 (input): " + [Ddc]::Get($m.Handle, 0x60)
        "VCP 0x10 (bright): " + [Ddc]::Get($m.Handle, 0x10)
        "Caps: " + [Ddc]::Caps($m.Handle)
        ""
    }
} finally { [Ddc]::Close($mons) }

"--- EDID names (WMI) ---"
Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction SilentlyContinue | ForEach-Object {
    $dec = { param($a) -join ($a | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) }
    "{0}  mfr={1} model={2} serial={3}" -f $_.InstanceName, (& $dec $_.ManufacturerName), (& $dec $_.UserFriendlyName), (& $dec $_.SerialNumberID)
}
