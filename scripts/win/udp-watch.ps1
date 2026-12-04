<#
.SYNOPSIS
  Find the process that exhausts the machine's UDP ports (System log: Tcpip 4266,
  "A request to allocate an ephemeral port number from the global UDP port space
  has failed due to all such ports being in use").

.DESCRIPTION
  Reads the UDP endpoint table every -IntervalSec seconds (GetExtendedUdpTable,
  one call, no admin needed) and counts sockets per process. Writes JSON lines to
  logs\udp-watch.jsonl (rotated to .1 at 5 MB):

    heartbeat   every -HeartbeatMin minutes: total now, and the largest total seen
                in that window with the processes that held it
    alert       total >= -AlertTotal (at most once a minute while it stays high)
    exhausted   a new Tcpip 4266 appeared in the System log: the snapshot now and
                the window's peak. A low total here means the ports are not held
                by sockets of this machine's processes (Hyper-V / HNS NAT).

  One instance at a time (named mutex). Stop it with Ctrl+C or by ending the
  process; it holds nothing.

  Read it:
    Get-Content logs\udp-watch.jsonl -Tail 20
    Select-String logs\udp-watch.jsonl -Pattern '"alert"|"exhausted"'

.EXAMPLE
  pwsh -NoProfile -File scripts\win\udp-watch.ps1 -Once     # print one snapshot
  pwsh -NoProfile -WindowStyle Hidden -File scripts\win\udp-watch.ps1
#>
param(
    [int]$IntervalSec  = 2,
    [int]$AlertTotal   = 3000,
    [int]$HeartbeatMin = 10,
    [int]$Top          = 8,
    [string]$Log       = '',
    [switch]$Once
)

$ErrorActionPreference = 'Stop'

if (-not ('UdpWatch.Table' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace UdpWatch {
    public static class Table {
        [DllImport("iphlpapi.dll")]
        static extern uint GetExtendedUdpTable(IntPtr table, ref int size, bool sort,
                                               int af, int tableClass, uint reserved);

        // pid -> { sockets, sockets on an ephemeral port }
        public static Dictionary<int, int[]> Snapshot(int ephemeralStart) {
            var d = new Dictionary<int, int[]>();
            Read(2, 12, 4, ephemeralStart, d);    // AF_INET:  addr(4) port(4) pid(4)
            Read(23, 28, 20, ephemeralStart, d);  // AF_INET6: addr(16) scope(4) port(4) pid(4)
            return d;
        }

        static void Read(int af, int rowSize, int portOffset, int eph, Dictionary<int, int[]> d) {
            int size = 0;
            GetExtendedUdpTable(IntPtr.Zero, ref size, false, af, 1, 0);  // UDP_TABLE_OWNER_PID
            for (int attempt = 0; attempt < 4; attempt++) {
                size += 8192;                                   // the table grows between calls
                IntPtr buf = Marshal.AllocHGlobal(size);
                try {
                    uint rc = GetExtendedUdpTable(buf, ref size, false, af, 1, 0);
                    if (rc == 122) continue;                    // ERROR_INSUFFICIENT_BUFFER
                    if (rc != 0) return;
                    int n = Marshal.ReadInt32(buf);
                    for (int i = 0; i < n; i++) {
                        IntPtr row = IntPtr.Add(buf, 4 + i * rowSize);
                        int raw = Marshal.ReadInt32(row, portOffset);
                        int port = ((raw & 0xFF) << 8) | ((raw >> 8) & 0xFF);  // network byte order
                        int pid = Marshal.ReadInt32(row, portOffset + 4);
                        int[] c;
                        if (!d.TryGetValue(pid, out c)) { c = new int[2]; d[pid] = c; }
                        c[0]++;
                        if (port >= eph) c[1]++;
                    }
                    return;
                } finally {
                    Marshal.FreeHGlobal(buf);
                }
            }
        }
    }
}
'@
}

$root = Resolve-Path (Join-Path $PSScriptRoot '..\..')
if (-not $Log) { $Log = Join-Path $root 'logs\udp-watch.jsonl' }
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

# The dynamic range as configured (default 49152 + 16384).
$ephStart = 49152; $ephCount = 16384
try {
    $txt = (netsh int ipv4 show dynamicport udp) -join "`n"
    if ($txt -match 'Start Port\s*:\s*(\d+)')      { $ephStart = [int]$Matches[1] }
    if ($txt -match 'Number of Ports\s*:\s*(\d+)') { $ephCount = [int]$Matches[1] }
} catch { }

$procCache = @{}
function Get-ProcInfo([int]$procId) {
    if ($procCache.ContainsKey($procId)) { return $procCache[$procId] }
    $name = $null; $cmd = $null
    try { $name = (Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { }
    try {
        $c = (Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop).CommandLine
        if ($c) { $cmd = $c.Substring(0, [Math]::Min(200, $c.Length)) }
    } catch { }
    # A service host's command line is hidden without admin; the services in it are
    # not (Dnscache = DNS Client, hns = Hyper-V networking, ...).
    if ($name -eq 'svchost' -or -not $cmd) {
        try {
            $svc = @(Get-CimInstance Win32_Service -Filter "ProcessId=$procId" -ErrorAction Stop | ForEach-Object Name)
            if ($svc) { $cmd = 'services: ' + ($svc -join ',') }
        } catch { }
    }
    $info = [ordered]@{ name = $name; cmd = $cmd }
    if ($name) { $procCache[$procId] = $info }     # a pid that is gone is looked up again
    return $info
}

function Get-Summary($snap) {
    $total = 0; $eph = 0
    foreach ($v in $snap.Values) { $total += $v[0]; $eph += $v[1] }
    $top = @($snap.GetEnumerator() | Sort-Object { $_.Value[0] } -Descending | Select-Object -First $Top | ForEach-Object {
        $i = Get-ProcInfo $_.Key
        [ordered]@{ pid = $_.Key; name = $i.name; udp = $_.Value[0]; ephemeral = $_.Value[1]; cmd = $i.cmd }
    })
    [ordered]@{ total = $total; ephemeral = $eph; ephemeral_capacity = $ephCount; top = $top }
}

function Write-Line([string]$event, $data) {
    $o = [ordered]@{ time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); event = $event }
    foreach ($k in $data.Keys) { $o[$k] = $data[$k] }
    $line = ($o | ConvertTo-Json -Depth 6 -Compress)
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 5MB) { Move-Item $Log "$Log.1" -Force }
    [System.IO.File]::AppendAllText($Log, $line + "`n", [System.Text.UTF8Encoding]::new($false))
}

function Get-Last4266Id {
    try {
        (Get-WinEvent -LogName System -MaxEvents 1 -ErrorAction Stop `
            -FilterXPath "*[System[Provider[@Name='Tcpip'] and EventID=4266]]").RecordId
    } catch { 0 }
}

if ($Once) {
    Get-Summary ([UdpWatch.Table]::Snapshot($ephStart)) | ConvertTo-Json -Depth 6
    return
}

$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\ceres-udp-watch', [ref]$created)
if (-not $created) { Write-Host 'udp-watch is already running.'; return }

try {
    $last4266   = Get-Last4266Id
    $windowEnd  = (Get-Date).AddMinutes($HeartbeatMin)
    $peak       = $null
    $peakTotal  = -1
    $lastAlert  = [datetime]::MinValue
    $lastEvtChk = Get-Date
    Write-Line 'start' ([ordered]@{ pid = $PID; interval_s = $IntervalSec; alert_total = $AlertTotal;
                                   ephemeral_start = $ephStart; ephemeral_capacity = $ephCount })

    while ($true) {
        $snap  = [UdpWatch.Table]::Snapshot($ephStart)
        $total = 0; foreach ($v in $snap.Values) { $total += $v[0] }

        if ($total -gt $peakTotal) { $peakTotal = $total; $peak = Get-Summary $snap }

        $now = Get-Date
        if ($total -ge $AlertTotal -and ($now - $lastAlert).TotalSeconds -ge 60) {
            Write-Line 'alert' (Get-Summary $snap)
            $lastAlert = $now
        }

        if (($now - $lastEvtChk).TotalSeconds -ge 15) {
            $lastEvtChk = $now
            $id = Get-Last4266Id
            if ($id -and $id -ne $last4266) {
                $last4266 = $id
                Write-Line 'exhausted' ([ordered]@{ now = (Get-Summary $snap); window_peak = $peak })
            }
        }

        if ($now -ge $windowEnd) {
            Write-Line 'heartbeat' ([ordered]@{ total = $total; window_peak = $peak })
            $windowEnd = $now.AddMinutes($HeartbeatMin)
            $peak = $null; $peakTotal = -1
            $procCache.Clear()
        }

        Start-Sleep -Seconds $IntervalSec
    }
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
