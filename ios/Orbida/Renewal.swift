import Foundation
import UserNotifications

/// How long this copy of Orbida still opens.
///
/// An app installed with a free Apple account stops opening after 7 days.
/// The end date is in the profile inside the app, but SideStore and AltStore
/// may renew an app without replacing that file, and iOS does not tell an
/// app its new date. So the later one counts: the profile's date, or 7 days
/// after the user said they renewed it, or the date Orbida on the PC left
/// here when it renewed the app (phone_renewer/src/phone.rs).
@MainActor
final class Renewal: ObservableObject {
    static let week: TimeInterval = 7 * 24 * 3600

    @Published private(set) var expires: Date?

    init() { update() }

    private static func profileDate() -> Date? {
        if let days = ProcessInfo.processInfo.environment["ORBIDA_DAYS_LEFT"].flatMap(Double.init) {
            return Date().addingTimeInterval(days * 24 * 3600)  // for screenshots
        }
        // A signed text with a property list in the middle.
        guard let url = Bundle.main.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url),
              let start = data.range(of: Data("<?xml".utf8)),
              let end = data.range(of: Data("</plist>".utf8), in: start.lowerBound..<data.endIndex),
              let plist = try? PropertyListSerialization.propertyList(
                from: data[start.lowerBound..<end.upperBound], format: nil) as? [String: Any]
        else { return nil }
        return plist["ExpirationDate"] as? Date
    }

    private static func dateFromPC() -> Date? {
        guard let library = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask).first,
              let text = try? String(contentsOf: library.appendingPathComponent("renewed-until.txt"), encoding: .utf8),
              let seconds = TimeInterval(text.trimmingCharacters(in: .whitespacesAndNewlines))
        else { return nil }
        return Date(timeIntervalSince1970: seconds)
    }

    /// Also called when the app comes back to the front: the PC may have renewed it meanwhile.
    func update() {
        guard let profile = Self.profileDate() else { return }
        let renewed = UserDefaults.standard.object(forKey: "renewed") as? Date
        expires = max(profile, renewed?.addingTimeInterval(Self.week) ?? profile, Self.dateFromPC() ?? profile)
    }

    /// Whole days left; nil when the date has passed yet the app opened, so it was renewed since.
    var daysLeft: Int? {
        guard let expires, expires > Date() else { return nil }
        return Int(expires.timeIntervalSinceNow / (24 * 3600))
    }

    var isUnknown: Bool { expires != nil && daysLeft == nil }

    func markRenewed() {
        UserDefaults.standard.set(Date(), forKey: "renewed")
        update()
        Task { await schedule(ask: true) }
    }

    var remindersOn: Bool { UserDefaults.standard.bool(forKey: "reminders") }

    func stopReminders() {
        UserDefaults.standard.set(false, forKey: "reminders")
        UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: ["renew-2", "renew-1"])
        objectWillChange.send()
    }

    /// Reminders two days and one day before the end.
    @discardableResult
    func schedule(ask: Bool) async -> Bool {
        let center = UNUserNotificationCenter.current()
        if ask {
            let allowed = (try? await center.requestAuthorization(options: [.alert, .sound])) ?? false
            UserDefaults.standard.set(allowed, forKey: "reminders")
            objectWillChange.send()
        }
        guard remindersOn, let expires else { return remindersOn }
        center.removePendingNotificationRequests(withIdentifiers: ["renew-2", "renew-1"])
        for days in [2, 1] {
            let date = expires.addingTimeInterval(-Double(days) * 24 * 3600)
            guard date > Date() else { continue }
            let content = UNMutableNotificationContent()
            content.title = String(localized: days == 2 ? "remind.two" : "remind.one")
            content.body = String(localized: "remind.body")
            content.sound = .default
            let trigger = UNTimeIntervalNotificationTrigger(timeInterval: date.timeIntervalSinceNow, repeats: false)
            try? await center.add(UNNotificationRequest(identifier: "renew-\(days)", content: content, trigger: trigger))
        }
        return true
    }
}
