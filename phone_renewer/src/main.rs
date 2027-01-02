//! Gives the Orbida app on a paired iPhone another 7 days.
//!
//! An app signed with a free Apple account opens for 7 days: as long as the
//! phone holds a valid provisioning profile for its signature. This program
//! signs in to Apple, asks for a new profile for the app that is already on
//! the phone and sends only that, over the cable or the home Wi-Fi. Renewing
//! makes and revokes no certificate and reinstalls nothing, so a tool that
//! installed the app (iloader) keeps working. It can also install the app
//! itself; that needs a certificate of its own.
//!
//! Orbida starts it and talks over stdin/stdout, one JSON object per line, so
//! the password is never on a command line. The first line is the request:
//!
//!   {"do": "find", "udid"?, "address"?, "networks"?}  is a phone within reach?
//!   {"do": "renew", "email", "password"?, "udid"?, "address"?, "networks"?, "interactive"}
//!       "address": where it was last; "networks": this computer's own addresses at home
//!   {"do": "install", "ipa", ...}                    as renew, for the whole app in that file
//!   {"do": "forget", "email"}                        delete what is saved
//!
//! A password that worked is saved in the system's password store. Answers:
//!
//!   {"event": "step", "step": "phone" | "apple" | "sending" | "installing"}
//!   {"event": "code", "sms", "error"?, "numbers": [{"id", "number"}]}
//!       wants one line: {"code"} or {"sms": id} or {"devices": true} or {"cancel": true}
//!   {"event": "certificate", "owner"}
//!       Apple has no room for another certificate; wants {"replace": true} to revoke this one
//!   {"event": "done", "no_wifi": why the phone could not be told to allow Wi-Fi, ...}   or   {"event": "error", "code", "detail"}

mod apple;
mod phone;
mod profile;

use std::{
    io::{BufRead, Write},
    net::Ipv4Addr,
    path::PathBuf,
};

use rootcause::prelude::*;
use serde_json::{Value, json};

/// Why it did not work, as a word Orbida has a text for, and the details for its log.
#[derive(Debug)]
pub struct Failure {
    pub code: &'static str,
    pub detail: String,
}

impl Failure {
    pub fn new(code: &'static str, detail: impl ToString) -> Self {
        Self { code, detail: detail.to_string() }
    }
}

pub type Outcome<T> = Result<T, Failure>;

pub fn say(message: Value) {
    let mut out = std::io::stdout().lock();
    // Orbida closing the pipe is not a reason to stop halfway.
    writeln!(out, "{message}").and_then(|()| out.flush()).ok();
}

pub fn read_line() -> Option<Value> {
    let mut line = String::new();
    std::io::stdin().lock().read_line(&mut line).ok()?;
    serde_json::from_str(&line).ok()
}

fn text(request: &Value, key: &str) -> Option<String> {
    request[key].as_str().map(str::trim).filter(|v| !v.is_empty()).map(str::to_owned)
}

fn places(request: &Value) -> phone::Places {
    let own = request["networks"].as_array().into_iter().flatten();
    phone::Places {
        last: text(request, "address").and_then(|a| a.parse().ok()),
        // Only home networks are looked through, never a public one.
        own: own.filter_map(|a| a.as_str()?.parse().ok()).filter(|a: &Ipv4Addr| a.is_private() || a.is_loopback()).collect(),
    }
}

async fn find(request: &Value) -> Outcome<Value> {
    let phone = phone::find(text(request, "udid").as_deref(), &places(request)).await?;
    let app = phone.app().await?;
    Ok(json!({ "udid": phone.udid, "name": phone.name, "address": phone.address, "bundle": app }))
}

async fn renew(request: &Value) -> Outcome<Value> {
    let email = text(request, "email").ok_or_else(|| Failure::new("bad_login", "no Apple account"))?.to_lowercase();
    let udid = text(request, "udid");

    say(json!({ "event": "step", "step": "phone" }));
    // The phone first: without it there is no reason to sign in to Apple.
    let phone = phone::find(udid.as_deref(), &places(request)).await?;
    let no_wifi = phone.allow_wifi().await;
    let bundle = phone.app().await?;
    let before = phone.profile_of(&bundle).await?;

    say(json!({ "event": "step", "step": "apple" }));
    // Not trimmed: a password may end with a space.
    let password = request["password"].as_str().filter(|p| !p.is_empty());
    let interactive = request["interactive"] == true;
    let new = apple::new_profile(&email, password, interactive, &phone, &bundle).await?;
    if let Some(before) = &before
        && !new.covers(before)
    {
        return Err(Failure::new("certificate", "the certificate this copy is signed with was revoked"));
    }

    say(json!({ "event": "step", "step": "sending" }));
    phone.send(&new, &bundle).await?;
    Ok(json!({
        "udid": phone.udid, "name": phone.name, "address": phone.address, "bundle": bundle, "no_wifi": no_wifi,
        "expires": new.expires_unix(),
    }))
}

async fn install(request: &Value) -> Outcome<Value> {
    let email = text(request, "email").ok_or_else(|| Failure::new("bad_login", "no Apple account"))?.to_lowercase();
    let ipa = PathBuf::from(text(request, "ipa").unwrap_or_default());
    if !ipa.is_file() {
        return Err(Failure::new("install", "the app's file is missing"));
    }
    say(json!({ "event": "step", "step": "phone" }));
    let phone = phone::find(text(request, "udid").as_deref(), &places(request)).await?;
    let no_wifi = phone.allow_wifi().await;
    say(json!({ "event": "step", "step": "apple" }));
    apple::install(&email, request["password"].as_str().filter(|p| !p.is_empty()), &phone, &ipa).await?;
    let bundle = phone.app().await?;
    let profile = phone.profile_of(&bundle).await?;
    let profile = profile.ok_or_else(|| Failure::new("install", "the phone has no profile for the app"))?;
    phone.tell_app(&bundle, &profile).await;
    Ok(json!({
        "udid": phone.udid, "name": phone.name, "address": phone.address, "bundle": bundle, "no_wifi": no_wifi,
        "expires": profile.expires_unix(),
    }))
}

#[tokio::main]
async fn main() {
    // ring needs no C toolchain on Windows.
    #[allow(deprecated)]
    rustls::crypto::ring::default_provider().install_default().ok();
    isideload::init().ok();

    let request = read_line().unwrap_or(Value::Null);
    let outcome = match request["do"].as_str() {
        Some("find") => find(&request).await,
        Some("renew") => renew(&request).await,
        Some("install") => install(&request).await,
        Some("forget") => apple::forget(&text(&request, "email").unwrap_or_default().to_lowercase()),
        _ => Err(Failure::new("internal", "unknown request")),
    };
    match outcome {
        Ok(mut done) => {
            done["event"] = "done".into();
            say(done);
        }
        Err(e) => {
            say(json!({ "event": "error", "code": e.code, "detail": e.detail }));
            std::process::exit(1);
        }
    }
}

/// One line for the log: the chain of reasons, without the source locations.
pub fn reasons(report: &Report) -> String {
    report.iter_reports().map(|r| r.format_current_context().to_string()).collect::<Vec<_>>().join(": ")
}
