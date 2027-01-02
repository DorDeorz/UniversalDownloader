//! The iPhone: found through Apple's device service (usbmuxd), by cable or on the same Wi-Fi.

use std::{net::IpAddr, time::Duration};

use idevice::{
    IdeviceError, IdeviceService,
    afc::opcode::AfcFopenMode,
    house_arrest::HouseArrestClient,
    installation_proxy::InstallationProxyClient,
    lockdown::LockdownClient,
    misagent::MisagentClient,
    provider::{IdeviceProvider, TcpProvider},
    usbmuxd::{Connection, UsbmuxdAddr, UsbmuxdDevice},
};
use plist::Value;
use tokio::time::timeout;

use crate::{Failure, Outcome, profile::Profile};

const LABEL: &str = "orbida";
/// Orbida's bundle id; the signing tool adds ".TEAMID" to it.
const APP: &str = "io.github.dordeorz.orbida";
/// A dozing phone accepts a connection and may then not answer.
const PATIENCE: Duration = Duration::from_secs(20);
const ATTEMPTS: u32 = 3;
/// Read by the app (ios/Orbida/Renewal.swift), which cannot see its new date itself.
const MARKER: &str = "/Library/renewed-until.txt";

#[derive(Debug)]
pub struct Phone {
    pub udid: String,
    pub name: String,
    /// Its address on the Wi-Fi; None by cable.
    pub address: Option<String>,
    provider: Box<dyn IdeviceProvider>,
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

/// The phone ``udid``, or the first one found. ``address`` is where it was last seen on the
/// Wi-Fi, for when Apple's service has not noticed it.
pub async fn find(udid: Option<&str>, address: Option<&str>) -> Outcome<Phone> {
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
        let provider = Box::new(device.to_provider(service.clone(), LABEL));
        match open(provider, udid, address).await {
            Ok(phone) => return Ok(phone),
            Err(e) => why = Some(e),
        }
    }
    if let (Some(udid), Some(ip)) = (udid, address.and_then(|a| a.parse::<IpAddr>().ok()))
        && let Ok(mut service) = service.connect(0).await
        && let Ok(pairing_file) = service.get_pair_record(udid).await
    {
        let provider = TcpProvider { addr: ip, scope_id: None, pairing_file, label: LABEL.into() };
        // Another device may have the address by now; then the session does not start.
        if let Ok(phone) = open(Box::new(provider), udid, Some(ip.to_string())).await {
            return Ok(phone);
        }
    }
    Err(why.unwrap_or_else(|| Failure::new("no_phone", "no phone by cable or on this Wi-Fi")))
}

async fn open(provider: Box<dyn IdeviceProvider>, udid: &str, address: Option<String>) -> Outcome<Phone> {
    let name = match timeout(PATIENCE, value(&*provider, "DeviceName")).await {
        Ok(name) => name.map_err(|e| match failure(e) {
            // Without a pair record the service answers with an error of its own.
            Failure { code: "phone", detail } if address.is_none() => Failure { code: "not_paired", detail },
            other => other,
        })?,
        Err(_) => return Err(Failure::new("no_phone", "the phone did not answer")),
    };
    Ok(Phone { udid: udid.to_owned(), name, address, provider })
}

impl Phone {
    /// Lets this computer reach the phone over Wi-Fi from now on ("Show this iPhone when on
    /// Wi-Fi" in Apple's app). Only possible by cable, and not worth failing for.
    pub async fn allow_wifi(&self) {
        if self.address.is_some() {
            return;
        }
        let work = async {
            let mut lockdown = LockdownClient::connect(&*self.provider).await?;
            lockdown.start_session(&self.provider.get_pairing_file().await?).await?;
            let domain = Some("com.apple.mobile.wireless_lockdown");
            lockdown.set_value("EnableWifiConnections", Value::Boolean(true), domain).await
        };
        timeout(PATIENCE, work).await.ok();
    }

    /// The bundle id Orbida has on this phone.
    pub async fn app(&self) -> Outcome<String> {
        let apps = patiently!({
            let mut proxy = InstallationProxyClient::connect(&*self.provider).await?;
            proxy.get_apps(Some("User"), None).await
        })?;
        let ours = |id: &&String| id.strip_prefix(APP).is_some_and(|rest| rest.is_empty() || rest.starts_with('.'));
        let mut ids: Vec<&String> = apps.keys().filter(ours).collect();
        ids.sort();
        ids.first().map(|id| id.to_string()).ok_or_else(|| Failure::new("no_app", "Orbida is not on this phone"))
    }

    async fn profiles(&self) -> Outcome<Vec<Profile>> {
        let all = patiently!(MisagentClient::connect(&*self.provider).await?.copy_all().await)?;
        Ok(all.into_iter().filter_map(Profile::parse).collect())
    }

    /// The newest profile the phone has for the app.
    pub async fn profile_of(&self, bundle: &str) -> Outcome<Option<Profile>> {
        let profiles = self.profiles().await?.into_iter().filter(|p| p.is_for(bundle));
        Ok(profiles.max_by_key(Profile::created_unix))
    }

    /// Gives the phone the profile and checks that it kept it.
    pub async fn send(&self, profile: &Profile, bundle: &str) -> Outcome<()> {
        patiently!(MisagentClient::connect(&*self.provider).await?.install(profile.data.clone()).await)?;
        if !self.profiles().await?.iter().any(|p| p.uuid() == profile.uuid()) {
            return Err(Failure::new("phone", "the phone did not keep the new profile"));
        }
        let note = self.leave_note(bundle, profile.expires_unix());
        timeout(PATIENCE, note).await.ok(); // the app then counts from the day it was installed
        Ok(())
    }

    async fn leave_note(&self, bundle: &str, expires: u64) -> Result<(), IdeviceError> {
        let house = HouseArrestClient::connect(&*self.provider).await?;
        let mut files = house.vend_container(bundle).await?;
        let mut note = files.open(MARKER, AfcFopenMode::WrOnly).await?;
        note.write_entire(expires.to_string().as_bytes()).await?;
        note.close().await
    }
}
