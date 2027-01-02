//! A provisioning profile: a signed message with a property list in the middle.

use std::time::{SystemTime, UNIX_EPOCH};

use plist::{Dictionary, Value};

#[derive(Debug, Clone)]
pub struct Profile {
    pub data: Vec<u8>,
    plist: Dictionary,
}

fn position(data: &[u8], what: &[u8]) -> Option<usize> {
    data.windows(what.len()).position(|w| w == what)
}

impl Profile {
    pub fn parse(data: Vec<u8>) -> Option<Self> {
        let start = position(&data, b"<?xml")?;
        let end = start + position(&data[start..], b"</plist>")? + b"</plist>".len();
        let plist = plist::from_bytes(&data[start..end]).ok()?;
        Some(Self { data, plist })
    }

    pub fn uuid(&self) -> &str {
        self.plist.get("UUID").and_then(Value::as_string).unwrap_or_default()
    }

    fn unix(&self, key: &str) -> u64 {
        let date = self.plist.get(key).and_then(Value::as_date).map(SystemTime::from);
        date.and_then(|d| d.duration_since(UNIX_EPOCH).ok()).map_or(0, |d| d.as_secs())
    }

    pub fn expires_unix(&self) -> u64 {
        self.unix("ExpirationDate")
    }

    pub fn created_unix(&self) -> u64 {
        self.unix("CreationDate")
    }

    /// Whether this is a profile for the app ``bundle`` ("TEAM.bundle" in the entitlements).
    pub fn is_for(&self, bundle: &str) -> bool {
        let id = self.plist.get("Entitlements").and_then(Value::as_dictionary);
        let id = id.and_then(|e| e.get("application-identifier")).and_then(Value::as_string);
        id.and_then(|id| id.split_once('.')).is_some_and(|(_team, app)| app == bundle)
    }

    fn certificates(&self) -> Vec<&[u8]> {
        let list = self.plist.get("DeveloperCertificates").and_then(Value::as_array);
        list.into_iter().flatten().filter_map(Value::as_data).collect()
    }

    /// Whether an app signed under ``before`` opens with this profile too: no certificate is gone.
    pub fn covers(&self, before: &Profile) -> bool {
        let mine = self.certificates();
        before.certificates().iter().all(|c| mine.contains(c))
    }
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub fn sample(app: &str, certificates: &[&str]) -> Profile {
        let certificates: String = certificates.iter().map(|c| format!("<data>{c}</data>")).collect();
        let text = format!(
            "\u{1}junk<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>\
             <key>UUID</key><string>u-1</string><key>ExpirationDate</key><date>2027-01-09T10:00:00Z</date>\
             <key>Entitlements</key><dict><key>application-identifier</key><string>{app}</string></dict>\
             <key>DeveloperCertificates</key><array>{certificates}</array></dict></plist>junk"
        );
        Profile::parse(text.into_bytes()).unwrap()
    }

    #[test]
    fn reads_the_plist_inside_the_signature() {
        let profile = sample("TEAM.io.github.dordeorz.orbida.TEAM", &["QQ=="]);
        assert_eq!((profile.uuid(), profile.expires_unix()), ("u-1", 1_799_488_800));
        assert!(profile.is_for("io.github.dordeorz.orbida.TEAM"));
        assert!(!profile.is_for("io.github.dordeorz.orbida"));
        assert!(Profile::parse(b"no profile".to_vec()).is_none());
    }

    #[test]
    fn a_revoked_certificate_is_noticed() {
        let before = sample("T.a", &["QQ=="]);
        assert!(sample("T.a", &["Qg==", "QQ=="]).covers(&before));
        assert!(!sample("T.a", &["Qg=="]).covers(&before));
    }
}
