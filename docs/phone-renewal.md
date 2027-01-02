# Renewing Orbida on the iPhone from the PC

An app installed with a free Apple account opens for 7 days. Orbida on the PC
can give the iPhone app another 7 days, by cable or while the phone is on the
same Wi-Fi: **iPhone** › **Renew on iPhone**.

## Setting it up (once)

1. The PC needs Apple's device service: "Apple Devices" from the Microsoft Store, or iTunes.
2. Connect the iPhone by cable, unlock it and tap **Trust**. In Orbida open **iPhone** › **Renew on
   iPhone** and sign in with an Apple account.
3. Press **Install on iPhone** and enter the code Apple sends. The app comes from the newest release; when
   that cannot be reached, Orbida asks for the `.ipa`. On the iPhone, trust the account (Settings › General ›
   VPN & Device Management) and turn on Developer Mode (Settings › Privacy & Security).

If the app is there already (installed with [iloader](https://iloader.app), for example), sign in with the
account it was installed with and press **Connect and renew** instead. Installing needs a certificate, and
Apple allows few of them: Orbida asks before it revokes one that another program made, because apps signed
with that one then stop opening. AltStore, SideStore and iloader do the same to Orbida's.

From then on Windows starts Orbida every hour without a window (a task named "Orbida iPhone" in Task
Scheduler; the switch in the same window turns it off). It renews when less than 4 days are left. The PC
must be on, and the iPhone on the same Wi-Fi. A notification says when Orbida is about to stop opening
or Apple wants a new code.

## How it works

- `phone_renewer/` is a small Rust program, `orbida-renew`, on [isideload](https://github.com/nab138/isideload)
  (Apple sign-in) and [idevice](https://github.com/jkcoxson/idevice) (the phone). `phone_renewal.py` starts
  it for each renewal and talks to it in JSON lines; the protocol is at the top of `src/main.rs`.
- It asks Apple for a new provisioning profile for the app that is on the phone and sends only that.
  Renewing makes and revokes no certificate and reinstalls nothing. When the certificate the app is signed
  with is gone, a profile cannot help: the app has to be installed again, and the window says so.
- It leaves the new date in the app's container (`Library/renewed-until.txt`), which the iPhone app shows.
- The first renewal by cable turns on the phone's Wi-Fi connection for this PC, as "Show this iPhone when
  on Wi-Fi" in Apple Devices does.
- Apple's service finds a phone on the Wi-Fi by multicast, which some routers do not pass between cable and
  Wi-Fi. When it lists no phone, `orbida-renew` tries the phone's last address, then the PC's own home
  network (the 254 neighbours of its private address, one port). Only the paired phone can answer.
- After a failure that reached Apple it waits 2 to 12 hours; after a wrong password or a missing code it
  stops until the user signs in again.

## What is stored and sent

- The password is in Windows Credential Manager ("Orbida iPhone") and is used only to sign in to Apple.
  **Forget account** deletes it. `%LOCALAPPDATA%\Orbida\phone-renewal.json` holds the account's email
  address, the phone's name, id and last Wi-Fi address, and the date.
- Apple expects sign-ins from an Apple device. The data describing one comes from iloader's public server,
  `ani.iloader.app`, which does not receive the account or the password.
- This is not an interface Apple documents. Apple can change it, and then Orbida needs an update. A separate
  Apple account for this keeps the main one out of it.

## Tests

`tests/test_phone_renewer.py` runs the real program against a pretend iPhone (`tests/fake_iphone.py`), with
Apple's answer from a file. A real sign-in and a real iPhone can only be tried by hand.
