//! The iPhone: found through Apple's device service (usbmuxd), by cable or on the same Wi-Fi.

use std::{
    net::{IpAddr, Ipv4Addr},
    pin::Pin,
    sync::Arc,
    time::Duration,
};

use idevice::{
    Idevice, IdeviceError, IdeviceService,
    afc::opcode::AfcFopenMode,
    heartbeat::HeartbeatClient,
    house_arrest::HouseArrestClient,
    installation_proxy::InstallationProxyClient,
    lockdown::LockdownClient,
    misagent::MisagentClient,
    pairing_file::PairingFile,
    provider::{IdeviceProvider, TcpProvider},
    usbmuxd::{Connection, UsbmuxdAddr, UsbmuxdDevice},
};
use plist::Value;
use tokio::{net::TcpStream, sync::oneshot, task::JoinSet, time::timeout};

use crate::{Failure, Outcome, profile::Profile};

const LABEL: &str = "orbida";
/// Orbida's bundle id; the signing tool adds ".TEAMID" to it.
const APP: &str = "io.github.dordeorz.orbida";
/// A dozing phone accepts a connection and may then not answer.
const PATIENCE: Duration = Duration::from_secs(20);
const ATTEMPTS: u32 = 3;
/// How long a neighbour may take to open a connection.
const KNOCK: Duration = Duration::from_millis(1500);
/// Read by the app (ios/Orbida/Renewal.swift), which cannot see its new date itself.
const MARKER: &str = "/Library/renewed-until.txt";

#[derive(Debug)]
pub struct Phone {
    pub udid: String,
    pub name: String,
    /// Its address on the Wi-Fi; None by cable.
    pub address: Option<String>,
    pub link: Link,
}

/// The way to the phone, by cable or over the Wi-Fi.
#[derive(Debug, Clone)]
pub struct Link(Arc<dyn IdeviceProvider>);

impl IdeviceProvider for Link {
    fn connect(&self, port: u16) -> Pin<Box<dyn Future<Output = Result<Idevice, IdeviceError>> + Send>> {
        self.0.connect(port)
    }

    fn label(&self) -> &str {
        self.0.label()
    }

    fn get_pairing_file(&self) -> Pin<Box<dyn Future<Output = Result<PairingFile, IdeviceError>> + Send>> {
        self.0.get_pairing_file()
    }
}

fn failure(e: IdeviceError) -> Failure {
    let code = match e {
        IdeviceError::PasswordProtected | IdeviceError::DeviceLocked => "locked",
        IdeviceError::InvalidHostID
        | IdeviceError::PairingDialogResponsePending
        | IdeviceError::UserDeniedPairing => "not_paired",
        _ => "phone",
    };
    Failure::new(code, format!("{e:?}"))
}

/// Runs a request on the phone, again when the phone drops off or does not answer.
macro_rules! patiently {
    ($work:expr) => {{
        let mut attempt = 1;
        loop {
            let error = match timeout(PATIENCE, async { $work }).await {
                Ok(Ok(value)) => break Ok(value),
                Ok(Err(e)) => failure(e),
                Err(_) => Failure::new("phone", "the phone did not answer"),
            };
            if attempt == ATTEMPTS || error.code != "phone" {
                break Err(error);
            }
            attempt += 1;
            tokio::time::sleep(Duration::from_secs(1)).await;
        }
    }};
}

async fn value(provider: &dyn IdeviceProvider, key: &str) -> Result<String, IdeviceError> {
    let mut lockdown = LockdownClient::connect(provider).await?;
    lockdown.start_session(&provider.get_pairing_file().await?).await?;
    Ok(lockdown.get_value(Some(key), None).await?.as_string().unwrap_or_default().to_owned())
}

/// Where else to look for a phone that Apple's service has not noticed on the Wi-Fi. It relies on
/// multicast, which many routers do not pass between their cable and their Wi-Fi.
#[derive(Debug, Default)]
pub struct Places {
    /// Where the phone was last seen.
    pub last: Option<Ipv4Addr>,
    /// This computer's own addresses at home; the phone is their neighbour.
    pub own: Vec<Ipv4Addr>,
}

/// The neighbours of ``own`` (its /24) where an iPhone may be: they answer on lockdown's port.
async fn neighbours(own: Ipv4Addr) -> Vec<Ipv4Addr> {
    let [a, b, c, _] = own.octets();
    let mut knocks = JoinSet::new();
    for host in (1..=254).map(|d| Ipv4Addr::new(a, b, c, d)).filter(|host| *host != own) {
        knocks.spawn(async move {
            let knock = TcpStream::connect((host, LockdownClient::LOCKDOWND_PORT));
            timeout(KNOCK, knock).await.is_ok_and(|r| r.is_ok()).then_some(host)
        });
    }
    knocks.join_all().await.into_iter().flatten().collect()
}

/// The phone ``udid`` on the home network, without Apple's service noticing it.
async fn find_nearby(service: &UsbmuxdAddr, udid: &str, places: &Places) -> Option<Phone> {
    let pairing_file = service.connect(0).await.ok()?.get_pair_record(udid).await.ok()?;
    let at = async |ip: Ipv4Addr| {
        let provider =
            TcpProvider { addr: IpAddr::V4(ip), scope_id: None, pairing_file: pairing_file.clone(), label: LABEL.into() };
        // Only the phone this pair record belongs to can start a session with it.
        open(Arc::new(provider), udid, Some(ip.to_string())).await.ok()
    };
    if let Some(ip) = places.last
        && timeout(KNOCK, TcpStream::connect((ip, LockdownClient::LOCKDOWND_PORT))).await.is_ok_and(|r| r.is_ok())
        && let Some(phone) = at(ip).await
    {
        return Some(phone);
    }
    // Twice: the first knock may only wake a dozing phone.
    for _ in 0..2 {
        for own in &places.own {
            for ip in neighbours(*own).await {
                if let Some(phone) = at(ip).await {
                    return Some(phone);
                }
            }
        }
    }
    None
}

/// The phone ``udid``, or the first one found.
pub async fn find(udid: Option<&str>, places: &Places) -> Outcome<Phone> {
    let service = UsbmuxdAddr::from_env_var().unwrap_or_default();
    let no_service = |e: IdeviceError| Failure::new("no_service", format!("{e:?}"));
    let mut devices = service.connect(0).await.map_err(no_service)?.get_devices().await.map_err(no_service)?;
    devices.retain(|d| udid.is_none_or(|u| u == d.udid));
    // The cable first: it is faster and does not doze.
    devices.sort_by_key(|d| d.connection_type != Connection::Usb);

    let mut why = None;
    for device in devices {
        let UsbmuxdDevice { connection_type, udid, .. } = &device;
        let address = match connection_type {
            Connection::Network(ip) => Some(ip.to_string()),
            _ => None,
        };
        let provider = Arc::new(device.to_provider(service.clone(), LABEL));
        match open(provider, udid, address).await {
            Ok(phone) => return Ok(phone),
            Err(e) => why = Some(e),
        }
    }
    if let Some(udid) = udid
        && let Some(phone) = find_nearby(&service, udid, places).await
    {
        return Ok(phone);
    }
    Err(why.unwrap_or_else(|| Failure::new("no_phone", "no phone by cable or on this Wi-Fi")))
}

/// Answers the phone's heartbeat for as long as the program runs. Over Wi-Fi the phone hangs up on
/// every other service while nobody does.
async fn keep_beating(link: Link, first: oneshot::Sender<()>) {
    let mut first = Some(first);
    loop {
        if let Ok(mut heart) = HeartbeatClient::connect(&link).await {
            let mut wait = PATIENCE.as_secs();
            while let Ok(interval) = heart.get_marco(wait).await
                && heart.send_polo().await.is_ok()
            {
                wait = interval + 10;
                if let Some(first) = first.take() {
                    first.send(()).ok();
                }
            }
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
}

async fn open(provider: Arc<dyn IdeviceProvider>, udid: &str, address: Option<String>) -> Outcome<Phone> {
    let name = match timeout(PATIENCE, value(&*provider, "DeviceName")).await {
        Ok(name) => name.map_err(|e| match failure(e) {
            // Without a pair record the service answers with an error of its own.
            Failure { code: "phone", detail } if address.is_none() => Failure { code: "not_paired", detail },
            other => other,
        })?,
        Err(_) => return Err(Failure::new("no_phone", "the phone did not answer")),
    };
    let link = Link(provider);
    if address.is_some() {
        let (first, beating) = oneshot::channel();
        let heart = tokio::spawn(keep_beating(link.clone(), first));
        if timeout(PATIENCE, beating).await.is_err() {
            heart.abort();
            return Err(Failure::new("phone", "the phone's heartbeat was not heard"));
        }
    }
    Ok(Phone { udid: udid.to_owned(), name, address, link })
}

impl Phone {
    /// Lets this computer reach the phone over Wi-Fi from now on ("Show this iPhone when on
    /// Wi-Fi" in Apple's app). Only possible by cable, and not worth failing for: says why it
    /// did not work, None when it did or there was nothing to do.
    pub async fn allow_wifi(&self) -> Option<String> {
        if self.address.is_some() {
            return None;
        }
        let work = async {
            let mut lockdown = LockdownClient::connect(&self.link).await?;
            lockdown.start_session(&self.link.get_pairing_file().await?).await?;
            let domain = Some("com.apple.mobile.wireless_lockdown");
            lockdown.set_value("EnableWifiConnections", Value::Boolean(true), domain).await?;
            // The phone may accept the request and still keep its own setting.
            lockdown.get_value(Some("EnableWifiConnections"), domain).await
        };
        match timeout(PATIENCE, work).await {
            Ok(Ok(Value::Boolean(true))) => None,
            Ok(Ok(kept)) => Some(format!("the phone kept {kept:?}")),
            Ok(Err(e)) => Some(format!("{e:?}")),
            Err(_) => Some("the phone did not answer".to_owned()),
        }
    }

    /// The bundle id Orbida has on this phone.
    pub async fn app(&self) -> Outcome<String> {
        let apps = patiently!({
            let mut proxy = InstallationProxyClient::connect(&self.link).await?;
            proxy.get_apps(Some("User"), None).await
        })?;
        let ours = |id: &&String| id.strip_prefix(APP).is_some_and(|rest| rest.is_empty() || rest.starts_with('.'));
        let mut ids: Vec<&String> = apps.keys().filter(ours).collect();
        ids.sort();
        ids.first().map(|id| id.to_string()).ok_or_else(|| Failure::new("no_app", "Orbida is not on this phone"))
    }

    async fn profiles(&self) -> Outcome<Vec<Profile>> {
        let all = patiently!(MisagentClient::connect(&self.link).await?.copy_all().await)?;
        Ok(all.into_iter().filter_map(Profile::parse).collect())
    }

    /// The newest profile the phone has for the app.
    pub async fn profile_of(&self, bundle: &str) -> Outcome<Option<Profile>> {
        let profiles = self.profiles().await?.into_iter().filter(|p| p.is_for(bundle));
        Ok(profiles.max_by_key(Profile::created_unix))
    }

    /// Gives the phone the profile and checks that it kept it.
    pub async fn send(&self, profile: &Profile, bundle: &str) -> Outcome<()> {
        patiently!(MisagentClient::connect(&self.link).await?.install(profile.data.clone()).await)?;
        if !self.profiles().await?.iter().any(|p| p.uuid() == profile.uuid()) {
            return Err(Failure::new("phone", "the phone did not keep the new profile"));
        }
        self.tell_app(bundle, profile).await;
        Ok(())
    }

    /// Lets the app know its new date. Not worth failing for: it then counts from its own profile.
    pub async fn tell_app(&self, bundle: &str, profile: &Profile) {
        timeout(PATIENCE, self.leave_note(bundle, profile.expires_unix())).await.ok();
    }

    async fn leave_note(&self, bundle: &str, expires: u64) -> Result<(), IdeviceError> {
        let house = HouseArrestClient::connect(&self.link).await?;
        let mut files = house.vend_container(bundle).await?;
        let mut note = files.open(MARKER, AfcFopenMode::WrOnly).await?;
        note.write_entire(expires.to_string().as_bytes()).await?;
        note.close().await
    }
}
