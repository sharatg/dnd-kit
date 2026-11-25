import AVFoundation
import Foundation
import Speech
import WebKit

/// Hold-to-talk for the game page. The page posts "start" / "stop" to `dndSpeech`;
/// results go back through window.dndSpeechResult(text, isFinal), dndSpeechEnd(),
/// and dndSpeechError(message). Uses Apple's speech recognition, so it works even
/// though the game is on a plain http address.
final class SpeechBridge: NSObject, WKScriptMessageHandler {
    weak var webView: WKWebView?

    private let recognizer = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var wantsToListen = false      // false once the button is let go (even before we started)

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let command = message.body as? String else { return }
        switch command {
        case "start":
            wantsToListen = true
            askThenStart()
        case "stop":
            wantsToListen = false
            finish()
        default:
            break
        }
    }

    // MARK: - Permissions

    private func askThenStart() {
        SFSpeechRecognizer.requestAuthorization { status in
            DispatchQueue.main.async {
                guard status == .authorized else {
                    self.call("dndSpeechError", "Allow Speech Recognition for this app in Settings")
                    return
                }
                AVAudioSession.sharedInstance().requestRecordPermission { granted in
                    DispatchQueue.main.async {
                        guard granted else {
                            self.call("dndSpeechError", "Allow the microphone for this app in Settings")
                            return
                        }
                        // The button may have been let go while the permission prompts were up.
                        if self.wantsToListen { self.start() } else { self.call("dndSpeechEnd", nil) }
                    }
                }
            }
        }
    }

    // MARK: - Listening

    private func start() {
        stop()
        guard let recognizer, recognizer.isAvailable else {
            call("dndSpeechError", "Speech recognition isn't available right now")
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playAndRecord, mode: .measurement, options: [.duckOthers, .defaultToSpeaker])
            try session.setActive(true, options: .notifyOthersOnDeactivation)

            let req = SFSpeechAudioBufferRecognitionRequest()
            req.shouldReportPartialResults = true
            request = req

            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            input.removeTap(onBus: 0)
            input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
                self?.request?.append(buffer)
            }
            engine.prepare()
            try engine.start()

            task = recognizer.recognitionTask(with: req) { [weak self] result, error in
                guard let self else { return }
                if let result {
                    let text = result.bestTranscription.formattedString
                    let isFinal = result.isFinal
                    DispatchQueue.main.async { self.call("dndSpeechResult", text, final: isFinal) }
                }
                if error != nil || (result?.isFinal ?? false) {
                    DispatchQueue.main.async {
                        guard self.task != nil else { return }      // already stopped on purpose
                        self.stop()
                        self.call("dndSpeechEnd", nil)
                    }
                }
            }
            call("dndSpeechStarted", nil)
        } catch {
            stop()
            call("dndSpeechError", "The microphone would not start")
        }
    }

    /// Button let go: stop recording and let the recognizer deliver its final words.
    private func finish() {
        guard task != nil else { return }
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        // Safety net: if no final result arrives, end anyway.
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
            guard let self, self.task != nil, !self.wantsToListen else { return }
            self.stop()
            self.call("dndSpeechEnd", nil)
        }
    }

    func stop() {
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        request?.endAudio()
        request = nil
        let t = task
        task = nil
        t?.cancel()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    // MARK: - Talking to the page

    private func call(_ function: String, _ text: String?, final: Bool = false) {
        guard let webView else { return }
        var arg = "null"
        if let text,
           let data = try? JSONSerialization.data(withJSONObject: [text]),
           let json = String(data: data, encoding: .utf8) {
            arg = String(json.dropFirst().dropLast())      // ["..."] -> "..."
        }
        webView.evaluateJavaScript("window.\(function) && window.\(function)(\(arg), \(final))", completionHandler: nil)
    }
}
