import SwiftUI

/// Renewing Orbida every 7 days: how long is left, and the two ways to do it.
struct RenewalView: View {
    @EnvironmentObject private var renewal: Renewal
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    var body: some View {
        Form {
            Section {
                if let days = renewal.daysLeft, let date = renewal.expires {
                    LabeledContent("renew.left") { Text("renew.count \(days)") }
                    LabeledContent("renew.until") { Text(date, format: .dateTime.day().month().hour().minute()) }
                } else {
                    Text("renew.unknown.long")
                }
            } footer: { Text("renew.why") }

            Section {
                Button("renew.sidestore") { open("sidestore://") }
                Button("renew.altstore") { open("altstore://") }
                Button("renew.done") { renewal.markRenewed() }
            } header: { Text("renew.now") } footer: { Text("renew.now.note") }

            Section {
                Toggle("renew.reminders", isOn: Binding(
                    get: { renewal.remindersOn },
                    set: { on in
                        if on {
                            Task { await renewal.schedule(ask: true) }
                        } else {
                            renewal.stopReminders()
                        }
                    }))
            }

            Section {
                ForEach(["auto.1", "auto.2", "auto.3", "auto.4", "auto.5"], id: \.self) { step in
                    Label {
                        Text(LocalizedStringKey(step))
                    } icon: {
                        Image(systemName: "\(step.suffix(1)).circle.fill")
                    }
                }
                Button("auto.open") { open("shortcuts://") }
            } header: { Text("auto.title") } footer: { Text("auto.note") }
        }
        .navigationTitle("renew.title").navigationBarTitleDisplayMode(.inline)
        .toolbar { Button("done") { dismiss() } }
    }

    private func open(_ address: String) {
        if let url = URL(string: address) { openURL(url) }
    }
}

struct SettingsView: View {
    @EnvironmentObject private var model: Model
    @State private var signingIn: SignInSite?
    @EnvironmentObject private var renewal: Renewal
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Toggle("settings.photos", isOn: $model.autoPhotos)
                } footer: { Text("settings.photos.note") }
                Section {
                    NavigationLink("renew.title") { RenewalView() }
                }
                Section {
                    TextField("settings.languages.hint", text: $model.subtitleLanguages)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                } header: { Text("settings.languages") } footer: { Text("settings.languages.note") }
                Section {
                    ForEach(Model.allSponsorParts, id: \.self) { part in
                        Toggle(LocalizedStringKey("sponsor." + part), isOn: Binding(
                            get: { model.sponsorParts.contains(part) },
                            set: { on in
                                if on { model.sponsorParts.insert(part) } else { model.sponsorParts.remove(part) }
                            }))
                    }
                } header: { Text("settings.sponsors") }
                Section {
                    ForEach(SignInSite.all) { site in
                        LabeledContent(site.name) {
                            if model.signedIn.contains(site.name) {
                                Button("signout", role: .destructive) { Task { await model.signOut(site) } }
                            } else {
                                Button("signin") { signingIn = site }
                            }
                        }
                    }
                } header: { Text("signin.title") } footer: { Text("signin.title.note") }
                Section {
                    ForEach(["share.1", "share.2", "share.3"], id: \.self) { step in
                        Label {
                            Text(LocalizedStringKey(step)).textSelection(.enabled)
                        } icon: {
                            Image(systemName: "\(step.suffix(1)).circle.fill")
                        }
                    }
                } header: { Text("share.title") }
                Section {
                    LabeledContent("settings.version") {
                        Text(verbatim: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "")
                    }
                    Text(verbatim: model.versions).font(.footnote).foregroundStyle(.secondary)
                    Link("settings.source", destination: URL(string: "https://github.com/DorDeorz/UniversalDownloader")!)
                }
            }
            .sheet(item: $signingIn) { SignInView(site: $0) }
            .onChange(of: model.signedIn) { _ in signingIn = nil }
            .navigationTitle("settings.title").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("done") { dismiss() } }
        }
    }
}
