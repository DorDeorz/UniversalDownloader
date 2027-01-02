//! Apple's side: signing in and asking for a new 7-day profile.

use std::{
    path::Path,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use isideload::{
    SideloadError,
    anisette::remote_v3::RemoteV3AnisetteProvider,
    auth::apple_account::{AppleAccount, TwoFactorCallbackParams, TwoFactorCallbackResponse},
    dev::{
        app_ids::{AppId, AppIdsApi},
        certificates::DevelopmentCertificate,
        developer_session::DeveloperSession,
        device_type::dev_url,
        devices::DevicesApi,
        teams::{DeveloperTeam, TeamsApi},
    },
    sideload::{
        SideloaderBuilder, TeamSelection,
        builder::{ExtensionsBehavior, ExtensionsBehaviorSelection, MaxCertsBehavior},
    },
    util::{
        callbacks::{ExtensionsBehaviorCallbackBox, MaxCertsCallbackBox},
        keyring_storage::KeyringStorage,
        storage::SideloadingStorage,
    },
};
use plist::Dictionary;
use rootcause::prelude::*;
use serde_json::{Value, json};
use tokio::time::timeout;

use crate::{Failure, Outcome, phone::Phone, profile::Profile, read_line, reasons, say};

/// Orbida's entries in the system's password store (Windows Credential Manager).
const STORE: &str = "Orbida iPhone";
/// What isideload remembers the "Mac" it signs in as under, so Apple asks for a code only once.
const MACHINE: &str = "ani_state_3";
/// An unattended run must not hang forever.
const PATIENCE: Duration = Duration::from_secs(180);
/// With someone there, this includes the time to type the code.
const PATIENCE_WITH_CODE: Duration = Duration::from_secs(15 * 60);
/// Signing and sending the whole app, with the questions it may ask.
const PATIENCE_TO_INSTALL: Duration = Duration::from_secs(30 * 60);
/// A profile with less than this left is not a new one.
const FRESH: Duration = Duration::from_secs(6 * 24 * 3600 + 12 * 3600);
/// Apple's answers that mean the address or the password is wrong, or the account is locked.
const BAD_LOGIN: [i64; 6] = [-20101, -20970, -20209, -22406, -20751, -21669];

fn store() -> KeyringStorage {
    KeyringStorage::new(STORE.into())
}

fn password_key(email: &str) -> String {
    format!("password/{email}")
}

pub fn forget(email: &str) -> Outcome<Value> {
    for key in [password_key(email), MACHINE.into()] {
        store().delete(&key).map_err(|e| Failure::new("store", reasons(&e)))?;
    }
    Ok(json!({}))
}

fn apple_failure(report: Report) -> Failure {
    let known = report.iter_reports().find_map(|r| r.downcast_current_context::<SideloadError>());
    let code = match known {
        Some(SideloadError::AuthWithMessage(code, _)) if BAD_LOGIN.contains(code) => "bad_login",
        _ => "apple",
    };
    Failure::new(code, reasons(&report))
}

async fn ask_code(params: TwoFactorCallbackParams) -> Result<TwoFactorCallbackResponse, Report> {
    let numbers: Vec<Value> =
        params.numbers.iter().map(|n| json!({ "id": n.id, "number": n.number_with_dial_code })).collect();
    say(json!({
        "event": "code", "sms": params.sms, "pick": params.unknown, "error": params.last_error, "numbers": numbers,
    }));
    let answer = tokio::task::spawn_blocking(read_line).await?.unwrap_or(Value::Null);
    Ok(if let Some(code) = answer["code"].as_str() {
        TwoFactorCallbackResponse::SubmitCode(code.trim().to_owned())
    } else if let Some(id) = answer["sms"].as_u64() {
        TwoFactorCallbackResponse::SendSms(id as u32)
    } else if answer["devices"] == true {
        TwoFactorCallbackResponse::SendToDevices
    } else {
        TwoFactorCallbackResponse::Abort
    })
}

/// A new profile for the app ``bundle``, as it is on the phone.
pub async fn new_profile(
    email: &str, typed: Option<&str>, interactive: bool, phone: &Phone, bundle: &str,
) -> Outcome<Profile> {
    #[cfg(feature = "fake-apple")]
    if let Some(file) = std::env::var_os("ORBIDA_RENEW_FAKE_PROFILE") {
        let data = std::fs::read(file).map_err(|e| Failure::new("apple", e))?;
        return Profile::parse(data).ok_or_else(|| Failure::new("apple", "not a profile"));
    }
    let patience = if interactive { PATIENCE_WITH_CODE } else { PATIENCE };
    let work = async {
        let mut session = start(email, typed, interactive).await?;
        fetch(&mut session, phone, bundle).await
    };
    timeout(patience, work).await.unwrap_or_else(|_| Err(Failure::new("apple", "Apple did not answer in time")))
}

/// Signs in with the password that was typed, or the saved one; one that works is saved.
async fn start(email: &str, typed: Option<&str>, interactive: bool) -> Outcome<DeveloperSession> {
    let password = match typed {
        Some(password) => password.to_owned(),
        None => store()
            .retrieve(&password_key(email))
            .map_err(|e| Failure::new("store", reasons(&e)))?
            .ok_or_else(|| Failure::new("bad_login", "no saved password"))?,
    };
    let session = sign_in(email, &password, interactive).await?;
    if typed.is_some() {
        store().store(&password_key(email), &password).map_err(|e| Failure::new("store", reasons(&e)))?;
    }
    Ok(session)
}

/// Apple allows few certificates: asks before one that another program made is revoked.
async fn ask_certificate(existing: Vec<DevelopmentCertificate>) -> Result<Option<Vec<String>>, Report> {
    let Some((certificate, serial)) = existing.iter().find_map(|c| Some((c, c.serial_number.clone()?))) else {
        return Ok(None);
    };
    let owner = certificate.machine_name.as_deref().or(certificate.name.as_deref()).unwrap_or("?");
    say(json!({ "event": "certificate", "owner": owner }));
    let answer = tokio::task::spawn_blocking(read_line).await?.unwrap_or(Value::Null);
    Ok((answer["replace"] == true).then(|| vec![serial]))
}

/// Signs the app in ``ipa`` with this account and installs it, over an older copy if there is one.
pub async fn install(email: &str, typed: Option<&str>, phone: &Phone, ipa: &Path) -> Outcome<()> {
    let work = async {
        let session = start(email, typed, true).await?;
        say(json!({ "event": "step", "step": "installing" }));
        let declined = Arc::new(AtomicBool::new(false));
        let noted = declined.clone();
        let certificates: MaxCertsCallbackBox = Box::new(move |existing| {
            let noted = noted.clone();
            Box::pin(async move {
                let answer = ask_certificate(existing).await?;
                noted.store(answer.is_none(), Ordering::Relaxed);
                Ok(answer)
            })
        });
        let mut sideloader =
            SideloaderBuilder::<MaxCertsCallbackBox, ExtensionsBehaviorCallbackBox>::new(session, email.to_owned())
                .team_selection(TeamSelection::First)
                .machine_name("Orbida".into())
                .storage(Box::new(store()))
                .extensions_behavior(ExtensionsBehaviorSelection::Fixed(ExtensionsBehavior::ReuseMain))
                .max_certs_behavior(MaxCertsBehavior::Prompt(certificates))
                .build();
        let done = sideloader
            .install_app(&phone.link, ipa.to_owned(), None::<fn(f32) -> std::future::Ready<()>>, None)
            .await;
        done.map(|_| ()).map_err(|e| {
            if declined.load(Ordering::Relaxed) {
                return Failure::new("declined", "the certificate was kept");
            }
            let failure = apple_failure(e);
            let full = ["maximum number of installed apps", "FreeProfileValidatedAppTracker"];
            if full.iter().any(|sign| failure.detail.contains(sign)) {
                return Failure { code: "too_many_apps", ..failure };
            }
            Failure { code: "install", ..failure }
        })
    };
    timeout(PATIENCE_TO_INSTALL, work).await.unwrap_or_else(|_| Err(Failure::new("install", "it took too long")))
}

async fn sign_in(email: &str, password: &str, interactive: bool) -> Outcome<DeveloperSession> {
    let machine = RemoteV3AnisetteProvider::default_provider().map_err(apple_failure)?.set_storage(Box::new(store()));
    let asked = Arc::new(AtomicBool::new(false));
    let callback = {
        let asked = asked.clone();
        move |params: TwoFactorCallbackParams| {
            asked.store(true, Ordering::Relaxed);
            async move {
                if interactive { ask_code(params).await } else { Ok(TwoFactorCallbackResponse::Abort) }
            }
        }
    };
    let account = AppleAccount::builder(email).anisette_provider(machine).login(password, callback).await;
    let mut account = account.map_err(|e| {
        let failure = apple_failure(e);
        let code_missing = asked.load(Ordering::Relaxed) && failure.code == "apple";
        if code_missing { Failure { code: "needs_code", ..failure } } else { failure }
    })?;
    DeveloperSession::from_account(&mut account).await.map_err(apple_failure)
}

async fn fetch(session: &mut DeveloperSession, phone: &Phone, bundle: &str) -> Outcome<Profile> {
    let teams = session.list_teams().await.map_err(apple_failure)?;
    let other = || Failure::new("other_account", format!("{bundle} was installed with another Apple account"));
    for team in &teams {
        let ids = session.list_app_ids(team, None).await.map_err(apple_failure)?.app_ids;
        if let Some(id) = ids.iter().find(|id| id.identifier == bundle) {
            session.ensure_device_registered(team, &phone.name, &phone.udid, None).await.map_err(apple_failure)?;
            return download(session, team, id).await.map_err(apple_failure);
        }
    }
    Err(other())
}

async fn download(session: &mut DeveloperSession, team: &DeveloperTeam, id: &AppId) -> Result<Profile, Report> {
    let mut answer = session.download_team_provisioning_profile(team, id, None).await?;
    let enough = SystemTime::now().duration_since(UNIX_EPOCH)? + FRESH;
    let expires = SystemTime::from(answer.date_expire).duration_since(UNIX_EPOCH)?;
    if expires < enough {
        // Apple handed out the one it already had. Once that is deleted from the account it
        // makes a new one; the phone keeps its own copy, so the app goes on opening.
        let mut body = Dictionary::new();
        body.insert("teamId".into(), team.team_id.clone().into());
        body.insert("provisioningProfileId".into(), answer.provisioning_profile_id.clone().into());
        session.send_dev_request_no_response(&dev_url("deleteProvisioningProfile", None), body).await?;
        answer = session.download_team_provisioning_profile(team, id, None).await?;
    }
    let data: Vec<u8> = answer.encoded_profile.into();
    Profile::parse(data).ok_or_else(|| report!("Apple's profile cannot be read"))
}
