import Photos
import SwiftUI

struct Job: Identifiable, Equatable {
    let id, title, status, error, path, kind, reason, site: String
    let percent: Int

    init?(_ value: [String: Any]) {
        guard let id = value["id"] as? String else { return nil }
        self.id = id
        title = value["title"] as? String ?? ""
        status = value["status"] as? String ?? ""
        error = value["error"] as? String ?? ""
        path = value["path"] as? String ?? ""
        kind = value["kind"] as? String ?? "video"
        reason = value["reason"] as? String ?? ""
        site = value["site"] as? String ?? ""
        percent = value["percent"] as? Int ?? 0
    }

    var isFinished: Bool { status == "ready" || status == "failed" }
}

struct SavedFile: Identifiable, Equatable {
    let url: URL
    let size: Int64
    let date: Date
    var id: String { url.lastPathComponent }
    var isVideo: Bool { url.pathExtension.lowercased() == "mp4" }
}

@MainActor
final class Model: ObservableObject {
    @Published var link = ""
    @Published var kind = UserDefaults.standard.string(forKey: "kind") ?? "video" {
        didSet { UserDefaults.standard.set(kind, forKey: "kind") }
    }
    @Published var quality = UserDefaults.standard.string(forKey: "quality") ?? "Best" {
        didSet { UserDefaults.standard.set(quality, forKey: "quality") }
    }
    @Published var audio = UserDefaults.standard.string(forKey: "audio") ?? "m4a" {
        didSet { UserDefaults.standard.set(audio, forKey: "audio") }
    }
    @Published var autoPhotos = UserDefaults.standard.bool(forKey: "autoPhotos") {
        didSet { UserDefaults.standard.set(autoPhotos, forKey: "autoPhotos") }
    }
    @Published var trim = ProcessInfo.processInfo.environment["ORBIDA_SCREEN"] == "trim"
    @Published var trimStart = ""
    @Published var trimEnd = ""
    @Published var subtitles = UserDefaults.standard.bool(forKey: "subtitles") {
        didSet { UserDefaults.standard.set(subtitles, forKey: "subtitles") }
    }
    @Published var subtitleLanguages = UserDefaults.standard.string(forKey: "subtitleLanguages") ?? "" {
        didSet { UserDefaults.standard.set(subtitleLanguages, forKey: "subtitleLanguages") }
    }
    @Published var skipSponsors = UserDefaults.standard.bool(forKey: "skipSponsors") {
        didSet { UserDefaults.standard.set(skipSponsors, forKey: "skipSponsors") }
    }
    /// SponsorBlock's names of the parts to cut (formats.SPONSORBLOCK_CATEGORIES).
    static let allSponsorParts = ["sponsor", "selfpromo", "interaction", "intro", "outro", "music_offtopic"]
    @Published var sponsorParts = Set(UserDefaults.standard.stringArray(forKey: "sponsorParts") ?? allSponsorParts) {
        didSet { UserDefaults.standard.set(Array(sponsorParts), forKey: "sponsorParts") }
    }
    @Published var signedIn: [String] = []
    @Published var signingIn: SignInSite?
    private var retryAfterSignIn: Job?
    @Published var jobs: [Job] = []
    @Published var files: [SavedFile] = []
    @Published var inPhotos: Set<String> = []
    @Published var message: String?
    @Published var ready = false
    @Published var versions = ""

    private var waiting: [String] = []  // links that arrived before Python was ready
    private var seen: Set<String> = []
    private var background = UIBackgroundTaskIdentifier.invalid

    var busy: Bool { jobs.contains { !$0.isFinished } }

    func start() async {
        loadFiles()
        let environment = ProcessInfo.processInfo.environment
        let report = Engine.documents.appendingPathComponent("selftest.json")
        let answer = await Engine.shared.start()
        if let error = answer["error"] as? String {
            message = error
            if environment["ORBIDA_SELFTEST"] != nil {
                let result: [String: Any] = ["done": true, "checks": ["start": ["ok": false, "seconds": 0, "error": error]]]
                try? JSONSerialization.data(withJSONObject: result).write(to: report)
            }
            return
        }
        versions = "yt-dlp \(answer["ytdlp"] ?? "?") · FFmpeg \(answer["ffmpeg"] ?? "?")"
        signedIn = answer["sites"] as? [String] ?? []
        ready = true
        if let server = environment["ORBIDA_SELFTEST"] {
            _ = await Engine.shared.send(["do": "selftest", "server": server,
                                          "report": report.path])
        }
        for link in waiting { await add(link) }
        waiting = []
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(nanoseconds: busy ? 400_000_000 : 1_500_000_000)
        }
    }

    func add(_ text: String) async {
        guard ready else { waiting.append(text); return }
        let answer = await Engine.shared.send([
            "do": "add", "text": text, "kind": kind, "choice": kind == "audio" ? audio : quality,
            "trim": trim, "trim_start": trimStart, "trim_end": trimEnd,
            "subtitles": subtitles, "subtitle_langs": subtitleLanguages,
            "sponsorblock": skipSponsors,
            "sponsorblock_categories": Self.allSponsorParts.filter(sponsorParts.contains).joined(separator: ","),
        ])
        if let error = answer["error"] as? String {
            message = error
        } else {
            message = nil
            link = ""
            (trim, trimStart, trimEnd) = (false, "", "")
        }
        await refresh()
    }

    func remove(_ job: Job) async {
        _ = await Engine.shared.send(["do": "remove", "id": job.id])
        await refresh()
    }

    func retry(_ job: Job) async {
        _ = await Engine.shared.send(["do": "retry", "id": job.id])
        await refresh()
    }

    // MARK: Signing in

    func signIn(_ name: String, then job: Job? = nil) {
        retryAfterSignIn = job
        signingIn = SignInSite.all.first { $0.name == name }
    }

    /// Hands the site's cookies to yt-dlp; true once they hold a signed-in session.
    func finishSignIn(_ site: SignInSite, cookies: [[String: Any]]) async -> Bool {
        let answer = await Engine.shared.send(["do": "sign_in", "site": site.name, "cookies": cookies])
        signedIn = answer["sites"] as? [String] ?? signedIn
        guard answer["ok"] as? Bool == true else { return false }
        signingIn = nil
        if let job = retryAfterSignIn {
            retryAfterSignIn = nil
            await retry(job)
        }
        return true
    }

    func signOut(_ site: SignInSite) async {
        await SignInSite.forgetCookies(of: site)
        let answer = await Engine.shared.send(["do": "sign_out", "site": site.name])
        signedIn = answer["sites"] as? [String] ?? []
    }

    private func refresh() async {
        let answer = await Engine.shared.send(["do": "jobs"])
        let now = (answer["jobs"] as? [[String: Any]] ?? []).compactMap(Job.init)
        guard now != jobs else { return }
        jobs = now
        UIApplication.shared.isIdleTimerDisabled = busy  // a locked iPhone pauses the download
        let new = now.filter { $0.status == "ready" && !seen.contains($0.id) }
        guard !new.isEmpty else { return }
        seen.formUnion(new.map(\.id))
        loadFiles()
        for job in new {
            if autoPhotos, job.kind == "video" { await saveToPhotos(URL(fileURLWithPath: job.path)) }
            // The finished file is in the list below, so its row above has done its work.
            // The self-test still looks at it.
            if ProcessInfo.processInfo.environment["ORBIDA_SELFTEST"] != nil { continue }
            _ = await Engine.shared.send(["do": "remove", "id": job.id])
        }
    }

    /// iOS gives an app that leaves the screen about half a minute; short downloads finish in it.
    func enteredBackground() {
        guard busy, background == .invalid else { return }
        background = UIApplication.shared.beginBackgroundTask { [weak self] in
            Task { @MainActor in self?.endBackground() }
        }
    }

    func endBackground() {
        guard background != .invalid else { return }
        UIApplication.shared.endBackgroundTask(background)
        background = .invalid
    }

    // MARK: Files

    func loadFiles() {
        let keys: [URLResourceKey] = [.fileSizeKey, .addedToDirectoryDateKey, .creationDateKey]
        let found = (try? FileManager.default.contentsOfDirectory(
            at: Engine.documents, includingPropertiesForKeys: keys, options: .skipsHiddenFiles)) ?? []
        files = found.filter { ["mp4", "m4a", "mp3"].contains($0.pathExtension.lowercased()) }.map { url in
            let values = try? url.resourceValues(forKeys: Set(keys))
            return SavedFile(url: url, size: Int64(values?.fileSize ?? 0),
                             date: values?.addedToDirectoryDate ?? values?.creationDate ?? .distantPast)
        }.sorted { $0.date > $1.date }
    }

    func delete(_ file: SavedFile) {
        do {
            try FileManager.default.removeItem(at: file.url)
        } catch {
            message = error.localizedDescription
        }
        loadFiles()
    }

    func saveToPhotos(_ url: URL) async {
        guard await PHPhotoLibrary.requestAuthorization(for: .addOnly) == .authorized else {
            message = String(localized: "photos.denied")
            return
        }
        do {
            try await PHPhotoLibrary.shared().performChanges {
                PHAssetCreationRequest.forAsset().addResource(with: .video, fileURL: url, options: nil)
            }
            inPhotos.insert(url.lastPathComponent)
        } catch {
            message = String(localized: "photos.failed") + " " + error.localizedDescription
        }
    }
}
