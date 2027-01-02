import SwiftUI

@main
struct OrbidaApp: App {
    @StateObject private var model = Model()
    @StateObject private var renewal = Renewal()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            HomeView()
                .environmentObject(model)
                .environmentObject(renewal)
                .task { await model.start() }
                .task { await renewal.schedule(ask: false) }
                .onOpenURL { url in
                    // orbida://add?link=... from the Shortcut in the share sheet
                    let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
                    if let link = items?.first(where: { $0.name == "link" })?.value {
                        Task { await model.add(link) }
                    }
                }
                .onChange(of: phase) { phase in
                    if phase == .background { model.enteredBackground() }
                    if phase == .active {
                        model.endBackground()
                        model.loadFiles()
                        renewal.update()
                        Task { await renewal.schedule(ask: false) }
                    }
                }
        }
    }
}
