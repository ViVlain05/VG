// VG Mic: tiny background app that records the voice command for VE.
// It is its own .app (with NSMicrophoneUsageDescription), so macOS asks for the mic for "VG Mic"
// and VG.app itself (and its Full Disk Access signature) stays untouched.
// Usage: open -g -n -a "VG Mic.app" --args <out.wav> <stopfile>
import AppKit
import AVFoundation

let args = CommandLine.arguments
guard args.count >= 3 else { exit(2) }
let out = URL(fileURLWithPath: args[1])
let stopPath = args[2]
var recorder: AVAudioRecorder?

func finish(_ marker: String) {
    FileManager.default.createFile(atPath: out.path + marker, contents: nil)
    exit(0)
}

func start() {
    let settings: [String: Any] = [
        AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16000.0, AVNumberOfChannelsKey: 1,
        AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
    ]
    do {
        let r = try AVAudioRecorder(url: out, settings: settings)
        recorder = r
        guard r.record(forDuration: 300) else { finish(".denied"); return }
    } catch { finish(".denied"); return }
    Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { _ in
        guard let r = recorder else { return }
        if FileManager.default.fileExists(atPath: stopPath) || !r.isRecording {
            r.stop()
            finish(".done")
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
switch AVCaptureDevice.authorizationStatus(for: .audio) {
case .authorized: start()
case .notDetermined:
    AVCaptureDevice.requestAccess(for: .audio) { ok in DispatchQueue.main.async { ok ? start() : finish(".denied") } }
default: finish(".denied")
}
// safety: never hang around longer than 6 minutes
DispatchQueue.main.asyncAfter(deadline: .now() + 360) { recorder?.stop(); finish(".done") }
app.run()
