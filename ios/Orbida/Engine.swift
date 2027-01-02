import Foundation

/// Talks to Python (ios/app/orbida_ios.py), one request at a time and never on the main thread.
final class Engine {
    static let shared = Engine()

    private let queue = DispatchQueue(label: "orbida.python", qos: .userInitiated)

    static var documents: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0] }

    /// Starts Python and yt-dlp; answers with the versions or an error.
    func start() async -> [String: Any] {
        await withCheckedContinuation { done in
            // Python's main thread; 16 MB like the threads Python makes itself.
            let thread = Thread {
                if let problem = orbida_start(Bundle.main.bundlePath) {
                    defer { free(problem) }
                    done.resume(returning: ["error": String(cString: problem)])
                    return
                }
                let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
                var hidden = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
                    .appendingPathComponent("sign-ins", isDirectory: true)
                try? FileManager.default.createDirectory(at: hidden, withIntermediateDirectories: true)
                var values = URLResourceValues()
                values.isExcludedFromBackup = true
                try? hidden.setResourceValues(values)
                done.resume(returning: Self.call([
                    "do": "setup", "documents": Self.documents.path, "caches": caches.path, "private": hidden.path,
                    "language": Bundle.main.preferredLocalizations.first ?? "en",
                    "allow_local": ProcessInfo.processInfo.environment["ORBIDA_SELFTEST"] != nil,
                ]))
            }
            thread.stackSize = 16 << 20
            thread.start()
        }
    }

    func send(_ request: [String: Any]) async -> [String: Any] {
        await withCheckedContinuation { done in
            queue.async { done.resume(returning: Self.call(request)) }
        }
    }

    private static func call(_ request: [String: Any]) -> [String: Any] {
        guard let data = try? JSONSerialization.data(withJSONObject: request),
              let text = String(data: data, encoding: .utf8),
              let answer = orbida_call(text) else { return ["error": "Bad request"] }
        defer { free(answer) }
        let object = try? JSONSerialization.jsonObject(with: Data(String(cString: answer).utf8))
        return object as? [String: Any] ?? ["error": "Bad answer"]
    }
}
