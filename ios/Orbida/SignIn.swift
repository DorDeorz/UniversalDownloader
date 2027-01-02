import SwiftUI
import WebKit

/// A site that shows some posts only to accounts; the names are browser_cookies.SITES'.
struct SignInSite: Identifiable, Equatable {
    let name, domain, address: String
    var id: String { name }

    static let all = [
        SignInSite(name: "Instagram", domain: "instagram.com", address: "https://www.instagram.com/accounts/login/"),
        SignInSite(name: "Reddit", domain: "reddit.com", address: "https://www.reddit.com/login/"),
        SignInSite(name: "X", domain: "x.com", address: "https://x.com/i/flow/login"),
        SignInSite(name: "TikTok", domain: "tiktok.com", address: "https://www.tiktok.com/login"),
        SignInSite(name: "Facebook", domain: "facebook.com", address: "https://m.facebook.com/login/"),
        SignInSite(name: "YouTube", domain: "youtube.com",
                   address: "https://accounts.google.com/ServiceLogin?service=youtube"
                       + "&continue=https%3A%2F%2Fm.youtube.com%2F"),
    ]

    @MainActor
    static func forgetCookies(of site: SignInSite) async {
        let store = WKWebsiteDataStore.default()
        let types = WKWebsiteDataStore.allWebsiteDataTypes()
        // YouTube's session belongs to the Google account.
        let domains = site.name == "YouTube" ? [site.domain, "google.com"] : [site.domain]
        let records = await store.dataRecords(ofTypes: types).filter { domains.contains($0.displayName) }
        await store.removeData(ofTypes: types, for: records)
    }
}

/// The site's own sign-in page. Closes by itself once the site has signed the user in.
struct SignInView: View {
    @EnvironmentObject private var model: Model
    @Environment(\.dismiss) private var dismiss
    let site: SignInSite
    @State private var missing = false

    var body: some View {
        NavigationStack {
            WebPage(address: site.address, loaded: { await check() })
                .ignoresSafeArea(edges: .bottom)
                .safeAreaInset(edge: .top) {
                    Text(missing ? "signin.missing" : "signin.note").font(.footnote)
                        .foregroundStyle(missing ? Color.orange : Color.secondary)
                        .frame(maxWidth: .infinity).padding(8).background(.bar)
                }
                .navigationTitle(Text(verbatim: site.name)).navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("cancel") { dismiss() } }
                    ToolbarItem(placement: .confirmationAction) {
                        Button("done") { Task { missing = await !check() } }
                    }
                }
        }
    }

    @discardableResult
    private func check() async -> Bool {
        let cookies = await WKWebsiteDataStore.default().httpCookieStore.allCookies().map { cookie in
            ["name": cookie.name, "value": cookie.value, "domain": cookie.domain, "path": cookie.path,
             "secure": cookie.isSecure, "expires": cookie.expiresDate?.timeIntervalSince1970 ?? 0] as [String: Any]
        }
        return await model.finishSignIn(site, cookies: cookies)
    }
}

private struct WebPage: UIViewRepresentable {
    let address: String
    let loaded: () async -> Void

    final class Coordinator: NSObject, WKNavigationDelegate {
        let loaded: () async -> Void
        init(loaded: @escaping () async -> Void) { self.loaded = loaded }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            Task { await loaded() }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(loaded: loaded) }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        // As Safari names itself; Google refuses pages that look embedded.
        configuration.applicationNameForUserAgent = "Version/18.5 Mobile/15E148 Safari/604.1"
        let view = WKWebView(frame: .zero, configuration: configuration)
        view.navigationDelegate = context.coordinator
        view.allowsBackForwardNavigationGestures = true
        if let url = URL(string: address) { view.load(URLRequest(url: url)) }
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}
}
