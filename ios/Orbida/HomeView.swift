import AVKit
import SwiftUI

struct HomeView: View {
    @EnvironmentObject private var model: Model
    @EnvironmentObject private var renewal: Renewal
    @State private var showRenewal = ProcessInfo.processInfo.environment["ORBIDA_SCREEN"] == "renewal"
    @State private var showSettings = ProcessInfo.processInfo.environment["ORBIDA_SCREEN"] == "settings"
    @State private var playing: SavedFile?
    @FocusState private var typing: Bool

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 12) {
                    if renewal.expires != nil { renewalRow }
                    form
                    ForEach(model.jobs) { JobRow(job: $0) }
                    if !model.files.isEmpty {
                        Text("files.title").font(.headline)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.top, 12).padding(.horizontal, 4)
                    }
                    ForEach(model.files) { file in
                        FileRow(file: file) { playing = file }
                    }
                }
                .padding(16)
            }
            .background(Backdrop())
            .scrollDismissesKeyboard(.interactively)
            .navigationTitle(Text(verbatim: "Orbida"))
            .toolbar {
                Button { showSettings = true } label: { Image(systemName: "gearshape") }
                    .accessibilityLabel(Text("settings.title"))
            }
        }
        .sheet(isPresented: $showRenewal) { NavigationStack { RenewalView() } }
        .sheet(isPresented: $showSettings) { SettingsView() }
        .sheet(item: $model.signingIn) { SignInView(site: $0) }
        .sheet(item: $playing) { file in
            VideoPlayer(player: AVPlayer(url: file.url)).ignoresSafeArea()
        }
    }

    private var renewalRow: some View {
        Button { showRenewal = true } label: {
            HStack(spacing: 10) {
                Image(systemName: "arrow.clockwise.circle.fill")
                Group {
                    if let days = renewal.daysLeft {
                        days == 0 ? Text("renew.today") : Text("renew.days \(days)")
                    } else {
                        Text("renew.unknown")
                    }
                }
                .font(.subheadline.weight(.medium)).multilineTextAlignment(.leading)
                Spacer()
                Image(systemName: "chevron.right").font(.footnote)
            }
            .foregroundStyle((renewal.daysLeft ?? 0) <= 2 ? Color.orange : Color("Muted"))
            .padding(.horizontal, 16).frame(minHeight: 48)
            .glass("Card", in: Capsule(), interactive: true)
        }
        .buttonStyle(.plain)
    }

    private var form: some View {
        VStack(spacing: 12) {
            HStack(spacing: 8) {
                TextField("link.placeholder", text: $model.link)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                    .keyboardType(.URL).submitLabel(.go).focused($typing)
                    .onSubmit(download)
                // The system's own button: it pastes without asking for permission each time.
                PasteButton(payloadType: String.self) { texts in
                    let text = texts.first ?? ""
                    Task { @MainActor in model.link = text }
                }
                .labelStyle(.iconOnly).buttonBorderShape(.capsule)
            }
            .padding(.leading, 18).padding(.trailing, 8).frame(minHeight: 52)
            .inset(in: Capsule())

            Picker("kind", selection: $model.kind) {
                Text("kind.video").tag("video")
                Text("kind.audio").tag("audio")
            }
            .pickerStyle(.segmented)

            HStack {
                Text(model.kind == "audio" ? "format" : "quality").foregroundStyle(Color("Muted"))
                Spacer()
                if model.kind == "audio" {
                    Picker("format", selection: $model.audio) {
                        Text(verbatim: "M4A").tag("m4a")
                        Text(verbatim: "MP3").tag("mp3")
                    }
                } else {
                    Picker("quality", selection: $model.quality) {
                        Text("quality.best").tag("Best")
                        ForEach(["1080p", "720p", "480p"], id: \.self) { Text(verbatim: $0).tag($0) }
                    }
                }
            }
            .pickerStyle(.menu).padding(.horizontal, 4)

            options

            Button(action: download) {
                Text(model.ready ? "download" : "starting").font(.headline)
                    .frame(maxWidth: .infinity, minHeight: 52)
                    .foregroundStyle(.white)
                    .glass("Button", in: Capsule(), tint: Color("Button"), interactive: true)
            }
            .disabled(!canDownload).opacity(canDownload ? 1 : 0.5)

            if let message = model.message {
                Text(message).font(.footnote).foregroundStyle(.red)
                    .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
            }
        }
        .padding(16)
        .glass("Card", in: RoundedRectangle(cornerRadius: 24))
    }

    @ViewBuilder
    private var options: some View {
        VStack(spacing: 10) {
            Toggle("trim", isOn: $model.trim.animation())
            if model.trim {
                HStack(spacing: 8) {
                    timeField("trim.start", text: $model.trimStart)
                    Text(verbatim: "–").foregroundStyle(Color("Muted"))
                    timeField("trim.end", text: $model.trimEnd)
                }
            }
            if model.kind == "video" { Toggle("subtitles", isOn: $model.subtitles) }
            Toggle("sponsors", isOn: $model.skipSponsors)
        }
        .foregroundStyle(Color("Muted")).tint(.accentColor).padding(.horizontal, 4)
    }

    private func timeField(_ title: LocalizedStringKey, text: Binding<String>) -> some View {
        TextField(title, text: text)
            .keyboardType(.numbersAndPunctuation).autocorrectionDisabled().focused($typing)
            .foregroundStyle(Color.primary).multilineTextAlignment(.center)
            .frame(minHeight: 44).inset(in: Capsule())
    }

    private var canDownload: Bool {
        model.ready && !model.link.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func download() {
        guard canDownload else { return }
        typing = false
        Task { await model.add(model.link) }
    }
}

private struct JobRow: View {
    @EnvironmentObject private var model: Model
    let job: Job

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(alignment: .leading, spacing: 6) {
                Text(job.title).font(.subheadline.weight(.semibold)).lineLimit(2)
                state.font(.footnote).foregroundStyle(job.status == "failed" ? Color.red : Color("Muted"))
                if job.status == "failed" {
                    HStack(spacing: 8) {
                        if job.reason == "sign_in" {
                            action("signin") { model.signIn(job.site, then: job) }
                        }
                        if job.reason != "trim_playlist" {
                            action("retry") { Task { await model.retry(job) } }
                        }
                    }
                }
                if job.status == "downloading" { ProgressView(value: Double(job.percent), total: 100) }
            }
            Spacer(minLength: 0)
            Button { Task { await model.remove(job) } } label: {
                Image(systemName: "xmark.circle.fill").font(.title2).foregroundStyle(Color("Muted"))
            }
            .frame(minWidth: 44, minHeight: 44)
            .accessibilityLabel(Text(job.isFinished ? "remove" : "cancel"))
        }
        .padding(16)
        .glass("Card", in: RoundedRectangle(cornerRadius: 24))
    }

    private func action(_ title: LocalizedStringKey, perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            Text(title).font(.footnote.weight(.semibold))
                .padding(.horizontal, 16).frame(minHeight: 44).inset(in: Capsule())
        }
        .buttonStyle(.plain)
    }

    private var failure: Text {
        switch job.reason {
        case "sign_in": return Text("signin.needed \(job.site)")
        case "trim_playlist": return Text("trim.playlist")
        default: return Text(job.error)
        }
    }

    private var state: Text {
        switch job.status {
        case "failed": return failure
        case "reading": return Text("state.reading")
        case "downloading": return Text("state.downloading \(job.percent)")
        case "preparing": return Text("state.preparing")
        case "ready": return Text("state.ready")
        default: return Text("state.waiting")
        }
    }
}

private struct FileRow: View {
    @EnvironmentObject private var model: Model
    let file: SavedFile
    let play: () -> Void
    @State private var confirming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Button(action: play) {
                HStack(spacing: 12) {
                    Image(systemName: file.isVideo ? "play.rectangle.fill" : "music.note")
                        .font(.title2).foregroundStyle(Color.accentColor).frame(width: 32)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(file.url.deletingPathExtension().lastPathComponent)
                            .font(.subheadline.weight(.semibold)).lineLimit(2).multilineTextAlignment(.leading)
                        Text(ByteCountFormatter.string(fromByteCount: file.size, countStyle: .file)
                             + " · " + file.url.pathExtension.uppercased())
                            .font(.footnote).foregroundStyle(Color("Muted"))
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            HStack(spacing: 8) {
                if file.isVideo {
                    let saved = model.inPhotos.contains(file.id)
                    Button { Task { await model.saveToPhotos(file.url) } } label: {
                        pill(Label(saved ? "photos.saved" : "photos.save",
                                   systemImage: saved ? "checkmark" : "photo.badge.plus"))
                    }
                    .disabled(saved)
                    .accessibilityHint(Text("photos.hint"))
                }
                ShareLink(item: file.url) { pill(Label("share", systemImage: "square.and.arrow.up")) }
                Button { confirming = true } label: {
                    Image(systemName: "trash").frame(width: 44, height: 44)
                        .inset(in: Circle())
                }
                .accessibilityLabel(Text("delete"))
            }
            .buttonStyle(.plain)
        }
        .padding(16)
        .glass("Card", in: RoundedRectangle(cornerRadius: 24))
        .confirmationDialog("delete.ask", isPresented: $confirming, titleVisibility: .visible) {
            Button("delete", role: .destructive) { model.delete(file) }
        }
    }

    private func pill(_ label: some View) -> some View {
        label.font(.footnote.weight(.semibold)).lineLimit(1).minimumScaleFactor(0.8)
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: 44)
            .inset(in: Capsule())
    }
}
