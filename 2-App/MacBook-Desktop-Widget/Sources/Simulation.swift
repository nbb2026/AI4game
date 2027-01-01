// Simulation widget: this Mac and up to two Windows PCs, one row each: load, temperature and memory, the progress of
// the simulation job (Monte-Carlo runs of the Python program, micromagnetic runs of mumax3; read over ssh), and how
// many standard jobs of each kind the computer finishes per hour.
// It expects this layout in the project folder: launcher logs `_remote\run_*.log` with lines such as
// "python <run> started", "mumax <run> done in 12.3 min", "mumax 3/12", "pause until <time>", "resume", "all done";
// finished Python runs in `results\<job>\maps\*.json` (or `results\<job>\python_v5\maps\*.json`), their number
// from `batches\<job>.json`. Python counts the results folder written last. Mumax is read from the newest log that
// has mumax lines: runs done = its "done in" lines since the last "start", runs in all = its "mumax n/N" lines;
// a run is going while a mumax3 process exists.
// Settings (UserDefaults): `sim.machines`, an array of dictionaries, one per PC:
//   ssh   = what to pass to ssh: an alias, or options and user@host
//   root  = the project folder on that PC (ASCII path, written with forward slashes: D:/my project)
//   name  = shown on the card (optional; default: its GPU)
//   mc, mumax = measured minutes per standard run (optional): one Monte-Carlo map of 300 x 300 sites and 10 000 steps
//           (with several workers: elapsed time / runs), and one mumax relax() of 1024 x 1024 cells
//   render = a folder with a Blender animation render (optional), shown as a second progress line under the folder's name
//           while it renders and for a day after: frames `renders\frames\f_0000.png`..., made by `build_scene.py` with
//           --start (first frame), --seconds and --resume, which are read from the running program, else from `render.cmd`
// and `sim.mac`, a dictionary with the same `mc` and `mumax` for this Mac (mumax3 itself needs an NVIDIA GPU).
// Without `sim.machines`, one PC from the older settings: `sim.root`, and `sim.host` (default: the Genshin card's host, else "winpc").

import SwiftUI
import AppKit
import IOKit

struct SimEngine {
    var done = 0
    var total = 0               // runs of this engine's job
    var running = false
    var run: String?            // the run in progress
    var started: Date?          // PC clock
    var perRun: Double?         // seconds one run takes (measured)
    var step: Int?              // step reached, of `steps`, where a run reports it
    var steps: Int?
    var stepTime: Double?       // seconds the run needed to reach `step`
}

/// A Blender animation render on a PC.
struct SimRender {
    var done = 0
    var total = 0
    var running = false
    var newest: Date?           // PC clock: when the last frame was written
    var perFrame: Double?       // seconds, from the frames written since this start; nil while it still prepares
}

struct SimStatus {
    enum State { case unknown, running, paused, done, stopped }
    var state = State.unknown
    var fetched = Date.distantPast
    var pcNow = Date.distantPast       // PC clock at the fetch
    var batch = ""
    var total = 0
    var mumax = SimEngine()
    var python = SimEngine()
    var render: SimRender?
    var pausedUntil: Date?
    var dailyPause = false             // the launcher's log shows it pausing
    var gpuName: String?
    var ramUsed: Double?        // GB
    var ramTotal: Double?
    var gpu: Int?               // load in percent, whole PC
    var cpu: Int?
    var gpuTemp: Int?           // °C: nvidia-smi
    var cpuTemp: Int?           // °C: LibreHardwareMonitor's local web server (CPU Package), its WMI, or a Windows thermal zone

    /// PC clock now, carried forward from the last fetch.
    func pcTime(_ now: Date) -> Date { pcNow.addingTimeInterval(now.timeIntervalSince(fetched)) }

    /// Fraction of the run in progress that is done (0...1), if it can be told.
    func currentFraction(_ e: SimEngine, _ now: Date) -> Double? {
        guard e.running else { return nil }
        if let s = e.step, let n = e.steps, n > 0 { return min(1, Double(s) / Double(n)) }
        if let per = e.perRun, per > 0, let t = e.started { return min(0.97, max(0, pcTime(now).timeIntervalSince(t) / per)) }
        return nil
    }

    func fraction(_ e: SimEngine, _ now: Date) -> Double {
        guard e.total > 0 else { return 0 }
        return min(1, (Double(e.done) + (currentFraction(e, now) ?? 0)) / Double(e.total))
    }

    /// Seconds of computing left for one engine, nil while there is nothing to measure it from.
    func remaining(_ e: SimEngine, _ now: Date) -> Double? {
        let left = max(0, e.total - e.done)
        if left == 0 { return 0 }
        var per = e.perRun
        var current: Double?
        if e.running, let s = e.step, let n = e.steps, let t = e.stepTime, s > 0 {
            let rate = t / Double(s)                      // seconds per step
            per = per ?? rate * Double(n)
            let sinceLine = max(0, pcTime(now).timeIntervalSince(e.started ?? pcNow) - t)
            current = max(0, rate * Double(n - s) - sinceLine)
        } else if e.running, let p = per, let t = e.started {
            current = max(0, p - pcTime(now).timeIntervalSince(t))
        }
        guard let per else { return nil }
        return e.running ? (current ?? per) + Double(left - 1) * per : Double(left) * per
    }

    /// When everything should be finished (Mac clock). Counts the launcher's daily pause (06:00-08:00) roughly, if it takes one.
    func eta(_ now: Date) -> Date? {
        guard state == .running || state == .paused else { return nil }
        let parts = [remaining(python, now), remaining(mumax, now)].compactMap { $0 }
        guard var rem = parts.max(), rem > 0 else { return nil }
        let cal = Calendar.current
        var t = now
        if state == .paused, let until = pausedUntil { t = max(now, until.addingTimeInterval(fetched.timeIntervalSince(pcNow))) }
        for _ in 0..<(dailyPause ? 30 : 0) {
            guard let six = cal.nextDate(after: t, matching: DateComponents(hour: 6, minute: 0), matchingPolicy: .nextTime) else { break }
            let room = six.timeIntervalSince(t)
            if rem <= room { break }
            rem -= room
            t = six.addingTimeInterval(2 * 3600)
        }
        return t.addingTimeInterval(rem)
    }
}

/// One Windows PC of the card.
struct SimMachine: Identifiable {
    let id: Int
    var name: String?
    let ssh: [String]
    let root: String
    var render: String?         // folder of a Blender render
    var mcMinutes: Double?      // measured minutes per standard run
    var mumaxMinutes: Double?
    var status = SimStatus()
    var error: String?
}

@MainActor
final class SimStore: ObservableObject {
    static let shared = SimStore()
    @Published var machines: [SimMachine] = []
    @Published var mac = MacLoad()
    let macMinutes = SimStore.macSpeeds(.standard)      // measured minutes per standard run on this Mac
    private var timer: Timer?
    @Published var pending: Set<Int> = []   // PCs being read
    var busy: Bool { !pending.isEmpty }
    var frames: [String: CGRect] = [:]    // button frames in the widget, for click hit-testing
    private var lastTry = Date.distantPast
    private let d = UserDefaults.standard

    // ASCII only (it travels over ssh stdin). __ROOT__ is replaced by the project folder, __RENDER__ by the render folder or nothing.
    nonisolated static let script = #"""
    $ErrorActionPreference='SilentlyContinue'
    $r='__ROOT__'
    $o=[ordered]@{now=(Get-Date -Format s); ok=(Test-Path $r)}
    $rd=@(Get-ChildItem "$r\results" -Directory)
    $lf=Get-ChildItem "$r\_remote\run_*.log" | Where-Object {-not (Select-String -Path $_.FullName -Pattern ' mumax | java ' -Quiet)} | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if($lf){$o.log=@(Get-Content $lf.FullName -Tail 120 | ForEach-Object {"$_"})}
    $mf=Get-ChildItem "$r\_remote\run_*.log" | Where-Object {Select-String -Path $_.FullName -Pattern ' mumax ' -Quiet} | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if($mf){$o.mlog=@(Get-Content $mf.FullName -Tail 400 | ForEach-Object {"$_"})}
    $pm=@(foreach($x in $rd){foreach($m in "$($x.FullName)\maps","$($x.FullName)\python_v5\maps"){if(Test-Path $m){Get-Item $m}}}) | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if($pm){
      $pd=$pm.Parent; if($pd.Name -eq 'python_v5'){$pd=$pd.Parent}
      $o.batch=$pd.Name
      $o.pdone=@(Get-ChildItem "$($pm.FullName)\*.json").Count
      $pb="$r\batches\$($pd.Name).json"
      if(Test-Path $pb){$o.ptotal=@((Get-Content $pb -Raw | ConvertFrom-Json).runs).Count}
    }
    $b=Get-ChildItem "$r\batches\*.json" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if($b){$o.total=@((Get-Content $b.FullName -Raw | ConvertFrom-Json).runs).Count}
    $pp=Get-CimInstance Win32_Process | Where-Object {$_.CommandLine -match 'run_kmap_batch'} | Sort-Object CreationDate | Select-Object -First 1
    if($pp){$o.pstart=$pp.CreationDate.ToString('s'); if($pm){$o.pnew=@(Get-ChildItem "$($pm.FullName)\*.json" | Where-Object {$_.LastWriteTime -gt $pp.CreationDate}).Count}}
    $o.procs=@(Get-CimInstance Win32_Process | Where-Object {$_.Name -match '^mumax3' -or $_.CommandLine -match 'run_kmap_batch'} | ForEach-Object {($_.Name -replace '\.exe$','')+'|'+$_.CreationDate.ToString('s')})
    $g=& nvidia-smi --query-gpu=utilization.gpu,temperature.gpu,name --format=csv,noheader,nounits 2>$null | Select-Object -First 1
    if($g){$gp="$g".Split(','); $o.gpu=$gp[0].Trim(); if($gp.Count -gt 1){$o.gput=$gp[1].Trim()}; if($gp.Count -gt 2){$o.gpun=$gp[2].Trim()}}
    $os=Get-CimInstance Win32_OperatingSystem
    if($os){$o.ramt=[int]($os.TotalVisibleMemorySize/1MB); $o.ramu=[int](($os.TotalVisibleMemorySize-$os.FreePhysicalMemory)/1MB)}
    $lj=Invoke-RestMethod -UseBasicParsing 'http://127.0.0.1:8085/data.json' -TimeoutSec 3
    if($lj){$ct=@{}; $q=[Collections.Queue]::new(); $q.Enqueue($lj); while($q.Count){$n=$q.Dequeue(); foreach($c in $n.Children){$q.Enqueue($c); if($c.SensorId -match 'cpu/\d+/temperature' -and "$($c.Value)" -match '^[\d.,]+'){$ct[$c.Text]=[double]($matches[0] -replace ',','.')}}}
      foreach($k in 'CPU Package','Core (Tctl/Tdie)','Core Max'){if($ct.ContainsKey($k)){$o.cput=[int]$ct[$k]; break}}}
    if($o.cput -eq $null){$ct=foreach($ns in 'root/LibreHardwareMonitor','root/OpenHardwareMonitor'){Get-CimInstance -Namespace $ns -ClassName Sensor | Where-Object {$_.SensorType -eq 'Temperature' -and $_.Identifier -match 'cpu'}}
      if($ct){$cp=@($ct | Where-Object {$_.Name -match 'Package|Max|Tctl'}); if(-not $cp){$cp=$ct}; $o.cput=[int](($cp | Measure-Object Value -Maximum).Maximum)}}
    if($o.cput -eq $null){$z=(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation | Measure-Object HighPrecisionTemperature -Maximum).Maximum; if($z -gt 2732){$o.cput=[int]($z/10-273.15)}}
    $c=(Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
    if($c -ne $null){$o.cpu=[int]$c}
    $v='__RENDER__'
    if($v -and (Test-Path "$v\renders\frames")){
      $bp=Get-CimInstance Win32_Process -Filter "Name='blender.exe'" | Where-Object {$_.CommandLine -match 'build_scene\.py' -and $_.CommandLine -notmatch '--stills'} | Select-Object -First 1
      $a=if($bp){$bp.CommandLine}else{(Get-Content "$v\render.cmd") -match 'build_scene\.py' -join ' '}
      $f0=if($a -match '--start[ =](\d+)'){[int]$matches[1]}else{900}
      $sec=if($a -match '--seconds[ =]([\d.]+)'){[double]$matches[1]}else{10}
      $fps=if((Get-Content "$v\build_scene.py" -TotalCount 40 | Out-String) -cmatch 'FPS[^=\r\n]*=\s*(\d+)'){[int]$matches[1]}else{30}
      $w=[ordered]@{total=[int][math]::Floor($sec*$fps+1e-6); done=0; on=[bool]$bp; new=0}
      $fr=@(Get-ChildItem "$v\renders\frames" -Filter 'f_*.png' | Sort-Object LastWriteTime,Name)
      if($fr.Count){
        $l=$fr[-1]; $w.at=$l.LastWriteTime.ToString('s')
        if($bp){$nf=@($fr | Where-Object {$_.LastWriteTime -gt $bp.CreationDate}); $w.new=$nf.Count; if($nf.Count -gt 1){$w.per=($l.LastWriteTime-$nf[0].LastWriteTime).TotalSeconds/($nf.Count-1)}}
        if(-not $bp -or $w.new -or $a -match '--resume'){$w.done=[int]($l.BaseName -replace '\D','')-$f0+1}
      }
      $o.render=$w
    }
    'SIM-JSON:'+($o | ConvertTo-Json -Compress)
    """#

    init() {
        machines = Self.configured(d)
        for i in machines.indices {
            if let cached = d.data(forKey: "sim.last.\(i)"), let at = d.object(forKey: "sim.lastAt.\(i)") as? Date,
               let s = Self.parse(cached, fetched: at) { machines[i].status = s }
        }
        timer = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.tick() }
        }
        refresh()
    }

    private static func number(_ v: Any?) -> Double? {
        let n = (v as? NSNumber)?.doubleValue ?? (v as? String).flatMap(Double.init)
        return n.flatMap { $0 > 0 ? $0 : nil }
    }

    static func macSpeeds(_ d: UserDefaults) -> (mc: Double?, mumax: Double?) {
        let m = d.dictionary(forKey: "sim.mac") ?? [:]
        return (number(m["mc"]), number(m["mumax"]))
    }

    static func configured(_ d: UserDefaults) -> [SimMachine] {
        if let list = d.array(forKey: "sim.machines") as? [[String: Any]] {
            return list.prefix(2).enumerated().compactMap { i, m in
                guard let ssh = m["ssh"] as? String, let root = m["root"] as? String, !ssh.isEmpty, !root.isEmpty else { return nil }
                return SimMachine(id: i, name: m["name"] as? String, ssh: ssh.split(separator: " ").map(String.init), root: root,
                                  render: (m["render"] as? String).flatMap { $0.isEmpty ? nil : $0 },
                                  mcMinutes: number(m["mc"]), mumaxMinutes: number(m["mumax"]))
            }
        }
        guard let root = d.string(forKey: "sim.root"), !root.isEmpty else { return [] }
        return [SimMachine(id: 0, ssh: [d.string(forKey: "sim.host") ?? d.string(forKey: "genshin.host") ?? "winpc"], root: root)]
    }

    // The Mac every 15 s, the PCs every minute (load and temperature are shown even with no runs).
    private func tick() {
        mac.update()
        if Date().timeIntervalSince(lastTry) >= 60 { refresh() }
    }

    func refresh() {
        mac.update()
        lastTry = Date()
        for i in machines.indices where !pending.contains(i) {
            pending.insert(i)
            let ssh = machines[i].ssh
            let script = Self.script.replacingOccurrences(of: "__ROOT__", with: machines[i].root.replacingOccurrences(of: "'", with: "''"))
                .replacingOccurrences(of: "__RENDER__", with: (machines[i].render ?? "").replacingOccurrences(of: "'", with: "''"))
            Task.detached {
                let result = Self.query(ssh: ssh, script: script)
                await MainActor.run {
                    self.pending.remove(i)
                    switch result {
                    case .success(let data):
                        if let s = Self.parse(data, fetched: Date()) {
                            self.machines[i].status = s
                            self.machines[i].error = nil
                            self.d.set(data, forKey: "sim.last.\(i)")
                            self.d.set(Date(), forKey: "sim.lastAt.\(i)")
                        } else { self.machines[i].error = "Folder not found" }
                    case .failure(let msg):
                        if self.machines[i].error != msg { Store.log("sim: PC \(i + 1): \(msg)") }
                        self.machines[i].error = msg
                    }
                }
            }
        }
    }

    nonisolated static func query(ssh: [String], script: String) -> Result<Data, String> {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/ssh")
        p.arguments = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"] + ssh + ["powershell -NoProfile -Command \"iex ([Console]::In.ReadToEnd())\""]
        let stdin = Pipe(), stdout = Pipe()
        p.standardInput = stdin
        p.standardOutput = stdout
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return .failure("Could not start ssh") }
        stdin.fileHandleForWriting.write(Data(script.utf8))
        try? stdin.fileHandleForWriting.close()
        let killer = DispatchWorkItem { if p.isRunning { p.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 40, execute: killer)
        let out = stdout.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        killer.cancel()
        guard let text = String(data: out, encoding: .utf8),
              let line = text.split(whereSeparator: \.isNewline).last(where: { $0.hasPrefix("SIM-JSON:") }) else {
            return .failure(p.terminationStatus == 255 ? "Unreachable" : "No status")
        }
        return .success(Data(line.dropFirst("SIM-JSON:".count).utf8))
    }

    nonisolated static func parse(_ data: Data, fetched: Date) -> SimStatus? {
        guard let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any], o["ok"] as? Bool == true else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        var s = SimStatus()
        s.fetched = fetched
        s.pcNow = (o["now"] as? String).flatMap(f.date(from:)) ?? fetched
        s.batch = o["batch"] as? String ?? ""
        s.total = o["total"] as? Int ?? 0
        s.python.done = o["pdone"] as? Int ?? 0
        s.gpu = (o["gpu"] as? String).flatMap { Int($0) }
        s.cpu = o["cpu"] as? Int
        s.gpuTemp = (o["gput"] as? String).flatMap(Double.init).map { Int($0.rounded()) }   // some drivers write "52.00"
        s.cpuTemp = o["cput"] as? Int
        s.gpuName = o["gpun"] as? String
        s.ramUsed = (o["ramu"] as? NSNumber)?.doubleValue
        s.ramTotal = (o["ramt"] as? NSNumber)?.doubleValue

        if let r = o["render"] as? [String: Any], let total = r["total"] as? Int, total > 0 {
            s.render = SimRender(done: min(total, max(0, r["done"] as? Int ?? 0)), total: total, running: r["on"] as? Bool ?? false,
                                 newest: (r["at"] as? String).flatMap(f.date(from:)), perFrame: (r["per"] as? NSNumber)?.doubleValue)
        }

        // The launchers' logs: what is running, how long runs took, pauses, the end.
        var finished = false
        var mumaxLogTotal: Int?
        func word(_ msg: String, _ i: Int) -> String? { let w = msg.split(separator: " "); return i < w.count ? String(w[i]) : nil }
        func read(_ lines: [String], _ kind: String, _ key: WritableKeyPath<SimStatus, SimEngine>, count: Bool) {
            for line in lines {
                guard let space = line.firstIndex(of: " "), let at = f.date(from: String(line[..<space])) else { continue }
                let msg = String(line[line.index(after: space)...])
                if msg.hasPrefix(kind + " ") {
                    if msg.hasSuffix(" started") { s[keyPath: key].run = word(msg, 1); s[keyPath: key].started = at }
                    else {
                        s[keyPath: key].run = nil
                        if let r = msg.range(of: " done in "), let m = Double(msg[r.upperBound...].split(separator: " ").first ?? "") {
                            s[keyPath: key].perRun = max(s[keyPath: key].perRun ?? 0, m * 60)
                            if count { s[keyPath: key].done += 1 }
                        }
                    }
                }
                if msg.hasPrefix("pause until "), let w = word(msg, 2) { s.dailyPause = true; s.pausedUntil = f.date(from: w); s[keyPath: key].run = nil }
                if msg.hasPrefix("resume") { s.pausedUntil = nil }
                if msg.hasPrefix("stop ") { s[keyPath: key].run = nil }
                if msg.contains("all done") { finished = true }
                else if msg.hasPrefix("start") || msg.hasPrefix("night start") { finished = false; if count { s[keyPath: key].done = 0 } }
                if count, let r = msg.range(of: #"mumax (\d+)/(\d+)"#, options: .regularExpression) {
                    mumaxLogTotal = Int(msg[r].split(separator: "/").last ?? "")
                }
            }
        }
        read(o["log"] as? [String] ?? [], "python", \.python, count: false)
        let pythonFinished = finished
        finished = false
        read(o["mlog"] as? [String] ?? [], "mumax", \.mumax, count: true)
        let mumaxFinished = finished
        let procs = (o["procs"] as? [String] ?? []).map { $0.split(separator: "|").first.map(String.init) ?? "" }
        s.mumax.running = procs.contains { $0.hasPrefix("mumax3") }
        s.python.running = procs.contains { $0.hasPrefix("python") }
        if !s.mumax.running { s.mumax.run = nil }
        if !s.python.running { s.python.run = nil }
        s.mumax.total = mumaxLogTotal ?? 0
        s.python.total = o["ptotal"] as? Int ?? s.total
        // The batch program finishes maps in groups and logs no single run: measure a run from the maps
        // finished since it started (not the ones an earlier start of the same job left there).
        if s.python.running, s.python.run == nil, let new = o["pnew"] as? Int, new > 0, let t0 = (o["pstart"] as? String).flatMap(f.date(from:)) {
            s.python.perRun = max(1, s.pcNow.timeIntervalSince(t0)) / Double(new)
        }

        let pythonDone = pythonFinished || (s.python.total > 0 && s.python.done >= s.python.total)
        let mumaxDone = s.mumax.total == 0 || mumaxFinished || s.mumax.done >= s.mumax.total
        if s.mumax.running || s.python.running { s.state = .running }
        else if pythonDone && mumaxDone { s.state = .done }
        else if let until = s.pausedUntil, until > s.pcNow { s.state = .paused }
        else { s.state = .stopped }
        return s
    }
}

// MARK: - View

/// The Mac's memory in use, as Activity Monitor counts "Memory Used": app memory + wired + compressed.
enum MemoryUsage {
    static func read() -> (used: Double, total: Double)? {
        var stats = vm_statistics64()
        var count = mach_msg_type_number_t(MemoryLayout<vm_statistics64>.size / MemoryLayout<integer_t>.size)
        let ok = withUnsafeMutablePointer(to: &stats) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics64(mach_host_self(), HOST_VM_INFO64, $0, &count)
            }
        }
        guard ok == KERN_SUCCESS else { return nil }
        let page = Double(vm_kernel_page_size)
        let app = Double(stats.internal_page_count) - Double(stats.purgeable_count)
        let used = (app + Double(stats.wire_count) + Double(stats.compressor_page_count)) * page
        return (used, Double(ProcessInfo.processInfo.physicalMemory))
    }
}

/// Load of this Mac: CPU over the time since the last reading, GPU as the graphics driver reports it.
struct MacLoad {
    var cpu: Int?
    var gpu: Int?
    private var last: (busy: Double, total: Double)?
    static let name: String = {
        var size = 0
        sysctlbyname("machdep.cpu.brand_string", nil, &size, nil, 0)
        var buf = [CChar](repeating: 0, count: max(1, size))
        sysctlbyname("machdep.cpu.brand_string", &buf, &size, nil, 0)
        return "Mac " + String(cString: buf).replacingOccurrences(of: "Apple ", with: "")
    }()

    mutating func update() {
        var info = host_cpu_load_info()
        var count = mach_msg_type_number_t(MemoryLayout<host_cpu_load_info>.size / MemoryLayout<integer_t>.size)
        let ok = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                host_statistics(mach_host_self(), HOST_CPU_LOAD_INFO, $0, &count)
            }
        }
        if ok == KERN_SUCCESS {
            let t = info.cpu_ticks, busy = Double(t.0) + Double(t.1) + Double(t.3), total = busy + Double(t.2)
            // The first reading covers the time since the Mac started: keep it only as the starting point.
            if let l = last, total > l.total, busy >= l.busy { cpu = Int(((busy - l.busy) / (total - l.total) * 100).rounded()) }
            if last == nil || total != last!.total { last = (busy, total) }
        }
        let service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOAccelerator"))
        guard service != 0 else { return }
        defer { IOObjectRelease(service) }
        let stats = IORegistryEntryCreateCFProperty(service, "PerformanceStatistics" as CFString, kCFAllocatorDefault, 0)?
            .takeRetainedValue() as? [String: Any]
        gpu = (stats?["Device Utilization %"] as? NSNumber)?.intValue
    }
}

/// One column of a computer's row: a value, a thin bar (if it is a share of something) and a small second line.
struct SimCell: View {
    let value: String?
    var fraction: Double? = nil
    var color: Color = .blue
    let sub: String
    let width: CGFloat

    var body: some View {
        VStack(spacing: 2) {
            Text(value ?? "–").font(.system(size: 11, weight: .bold, design: .rounded).monospacedDigit())
                .foregroundStyle(value == nil ? Color.secondary : Color.primary).frame(height: 13)
            if let f = fraction { SimBar(fraction: f, color: color).frame(width: width - 8) }
            else { Color.clear.frame(height: 3) }
            Text(sub).font(.system(size: 8.5).monospacedDigit()).foregroundStyle(.secondary)
                .lineLimit(1).minimumScaleFactor(0.8).frame(height: 10)
        }
        .frame(width: width)
    }
}

struct SimBar: View {
    let fraction: Double
    let color: Color
    var body: some View {
        GeometryReader { g in
            ZStack(alignment: .leading) {
                Capsule().fill(Color.primary.opacity(0.1))
                Capsule().fill(color).frame(width: max(3, g.size.width * min(max(fraction, 0), 1)))
            }
        }.frame(height: 3)
    }
}

// Two cells wide: 344×164 card, inset 8pt in a 360×180 window. A row for the Mac and one for each PC.
struct SimulationWidgetView: View {
    @ObservedObject var store: SimStore
    private let load: CGFloat = 34, speed: CGFloat = 46     // column widths

    var body: some View {
        TimelineView(.periodic(from: .now, by: 20)) { ctx in
            let now = ctx.date
            VStack(alignment: .leading, spacing: 0) {
                HStack(spacing: 0) {
                    HStack(spacing: 4) {
                        Image(systemName: "atom").foregroundStyle(Color(red: 0.85, green: 0.47, blue: 0.34))
                        Text("Simulation").font(.system(size: 13, weight: .bold)).fixedSize()
                        RefreshChip(showsLabel: false, busy: store.busy)
                    }
                    Spacer(minLength: 0)
                    head("CPU", load); head("GPU", load); head("RAM", load); head("MC/h", speed); head("mumax/h", speed)
                }
                .frame(height: 20)
                Spacer(minLength: 2)
                macRow
                ForEach(store.machines) { m in
                    Spacer(minLength: 2)
                    row(m, now)
                }
                if store.machines.isEmpty {
                    Spacer(minLength: 2)
                    Text("Add your PCs with the sim.machines setting (see the README)")
                        .font(.system(size: 8.5)).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .padding(.horizontal, 14).padding(.top, 11).padding(.bottom, 12)
            .frame(width: 344, height: 164, alignment: .topLeading)
            .background(CardBackground())
            .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
            .onPreferenceChange(RowFramesKey.self) { frames in
                MainActor.assumeIsolated { store.frames = frames }
            }
            .contextMenu {
                Button("Refresh now") { store.refresh() }
                Divider()
                Button("Hide this widget") { WidgetManager.shared.setVisible(.sim, false) }
                Button("Quit MacBook Desktop Widget") { NSApp.terminate(nil) }
            }
            .padding(8)
        }
    }

    private func head(_ title: String, _ width: CGFloat) -> some View {
        Text(title).font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary).lineLimit(1).frame(width: width)
    }

    private var macRow: some View {
        let ram = MemoryUsage.read(), gb = 1_073_741_824.0
        return HStack(spacing: 0) {
            name(MacLoad.name, dot: .gray, job: "this Mac", fraction: nil, color: .gray)
            percent(store.mac.cpu, " ")
            percent(store.mac.gpu, " ")
            memory(ram.map { $0.used / gb }, ram.map { $0.total / gb })
            rate(store.macMinutes.mc)
            rate(store.macMinutes.mumax)
        }
    }

    private func row(_ m: SimMachine, _ now: Date) -> some View {
        let s = m.status
        // Old numbers are dimmed: the PC did not answer, or has not for a while.
        let stale = m.error != nil || now.timeIntervalSince(s.fetched) > 600
        let e = engine(s)
        // The render: while it runs, and for a day after its last frame.
        let render = m.render == nil ? nil : s.render.flatMap { r in
            r.running || r.newest.map { s.pcTime(now).timeIntervalSince($0) < 86400 } == true ? r : nil
        }
        return HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                name(m.name ?? shortGPU(s.gpuName) ?? "PC \(m.id + 1)",
                     dot: m.error != nil ? .orange : render?.running == true ? .green : color(s.state),
                     job: m.error ?? job(s, now), fraction: e.map { s.fraction($0, now) }, color: e?.running == true ? .green : .gray)
                if let r = render {
                    progress(Double(r.done) / Double(r.total), r.running ? .green : .gray,
                             renderJob(r, folder: m.render ?? "", s, now)).padding(.trailing, 6)
                }
            }
            Group {
                percent(s.cpu, s.cpuTemp.map { "\($0) °C" } ?? " ")
                percent(s.gpu, s.gpuTemp.map { "\($0) °C" } ?? " ")
                memory(s.ramUsed, s.ramTotal)
            }.opacity(stale ? 0.4 : 1)
            rate(m.mcMinutes)
            rate(m.mumaxMinutes)
        }
    }

    private func name(_ title: String, dot: Color, job: String, fraction: Double?, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                Circle().fill(dot).frame(width: 6, height: 6)
                Text(title).font(.system(size: 11, weight: .semibold)).lineLimit(1)
            }.frame(height: 13)
            progress(fraction, color, job)
        }
        .padding(.trailing, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// A progress bar (or its empty place) with a line of text under it.
    private func progress(_ fraction: Double?, _ color: Color, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            if let f = fraction { SimBar(fraction: f, color: color) } else { Color.clear.frame(height: 3) }
            Text(text).font(.system(size: 8.5).monospacedDigit()).foregroundStyle(.secondary)
                .lineLimit(1).minimumScaleFactor(0.8).frame(height: 10)
        }
    }

    /// "MMD 1830/4095 · 20:10": the folder's name, the frames and when it ends.
    private func renderJob(_ r: SimRender, folder: String, _ s: SimStatus, _ now: Date) -> String {
        let label = folder.split(whereSeparator: { $0 == "/" || $0 == "\\" }).last.map(String.init) ?? "Render"
        let count = "\(label) \(r.done)/\(r.total)"
        if r.done >= r.total { return count + " · done" }
        guard r.running else { return count + " · stopped" }
        guard let per = r.perFrame, let at = r.newest else { return count + " · preparing" }   // physics is baked before the first frame
        if s.pcNow.timeIntervalSince(at) > max(600, per * 20) { return count + " · no new frames" }
        return count + " · " + dayTime(s.fetched.addingTimeInterval(Double(r.total - r.done) * per - s.pcNow.timeIntervalSince(at)), now)
    }

    private func percent(_ v: Int?, _ sub: String) -> some View {
        SimCell(value: v.map { "\($0)%" }, fraction: v.map { Double($0) / 100 }, sub: sub, width: load)
    }

    private func memory(_ used: Double?, _ total: Double?) -> some View {
        let f = used.flatMap { u in total.flatMap { $0 > 0 ? u / $0 : nil } }
        return SimCell(value: f.map { "\(Int(($0 * 100).rounded()))%" }, fraction: f, color: barColor((f ?? 0) * 100),
                       sub: total.map { String(format: "%.0f GB", $0) } ?? " ", width: load)
    }

    /// Speed: standard runs per hour, with the time one takes under it.
    private func rate(_ minutes: Double?) -> some View {
        SimCell(value: minutes.map { String(format: $0 < 0.6 ? "%.0f" : "%.1f", 60 / $0) },
                sub: minutes.map { $0 < 1 ? String(format: "%.1f s", $0 * 60) : String(format: "%.1f min", $0) } ?? "no data",
                width: speed)
    }

    /// "NVIDIA GeForce RTX 4060 Laptop GPU" → "RTX 4060"
    private func shortGPU(_ n: String?) -> String? {
        guard var n else { return nil }
        for w in ["NVIDIA ", "GeForce ", " Laptop GPU"] { n = n.replacingOccurrences(of: w, with: "") }
        return n
    }

    /// The job to show: the one running, else the Python job (if there is one), else mumax.
    private func engine(_ s: SimStatus) -> SimEngine? {
        if s.python.running, s.python.total > 0 { return s.python }
        if s.mumax.running, s.mumax.total > 0 { return s.mumax }
        if s.python.total > 0 { return s.python }
        return s.mumax.total > 0 ? s.mumax : nil
    }

    private func job(_ s: SimStatus, _ now: Date) -> String {
        guard let e = engine(s) else {
            return s.python.running ? "MC running" : s.mumax.running ? "mumax running" : s.state == .unknown ? "Loading…" : "idle"
        }
        let mumax = s.mumax.running && !s.python.running || s.python.total == 0
        let count = (mumax ? "mumax " : "MC ") + "\(e.done)/\(e.total)"
        switch s.state {
        case .running: return s.eta(now).map { count + " · " + dayTime($0, now) } ?? count
        case .paused: return count + " · paused"
        case .stopped: return count + " · stopped"
        default: return count + " · done"
        }
    }

    func color(_ state: SimStatus.State) -> Color {
        switch state {
        case .running: return .green
        case .paused: return .orange
        case .done: return .blue
        case .stopped: return .red
        case .unknown: return .gray
        }
    }

    /// When the job ends: the time today, else the weekday too ("Mon 20:30").
    func dayTime(_ d: Date, _ now: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = Calendar.current.isDate(d, inSameDayAs: now) ? "HH:mm" : "EEE HH:mm"
        return f.string(from: d)
    }
}
