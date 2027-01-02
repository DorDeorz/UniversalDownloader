"""An iPhone with Orbida on it, as Apple's device service shows it: enough of usbmuxd, lockdown
and the services orbida-renew uses to run the real program against (test_phone_renewer.py)."""

import plistlib
import socket
import ssl
import struct
import subprocess
import threading
import time
from datetime import datetime

UDID = "00008110-000A1B2C3D4E5F60"
BUNDLE = "io.github.dordeorz.orbida.TEAM123456"
LOCKDOWN = 62078
SERVICES = {"com.apple.mobile.installation_proxy": 50001, "com.apple.misagent": 50002,
            "com.apple.mobile.house_arrest": 50003, "com.apple.mobile.heartbeat": 50004}
AFC_MAGIC = b"CFA6LPAA"


def profile(uuid, expires, created, certificates, bundle=BUNDLE):
    """A provisioning profile: a property list with a signature around it."""
    return b"\x30\x80 signature " + plistlib.dumps({
        "UUID": uuid, "ExpirationDate": datetime.fromisoformat(expires),
        "CreationDate": datetime.fromisoformat(created), "DeveloperCertificates": list(certificates),
        "Entitlements": {"application-identifier": f"TEAM123456.{bundle}"}}) + b" signature"


def _certificate(folder):
    cert, key = str(folder / "cert.pem"), str(folder / "key.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-subj", "/CN=iPhone",
                    "-keyout", key, "-out", cert], check=True, capture_output=True)
    return cert, key


class FakeIPhone:
    """Serves on a free local port; ``address`` goes into USBMUXD_SOCKET_ADDRESS."""

    def __init__(self, folder, profiles=(), apps=(BUNDLE,), wifi=False, locked=False, attached=True, drops=0, at=None):
        self.profiles, self.apps = list(profiles), list(apps)
        self.wifi, self.locked, self.attached = wifi, locked, attached
        self.drops = drops  # connections that end without an answer first, like a dozing phone's
        self.values, self.files = {}, {}
        self.cert, self.key = _certificate(folder)
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self.listener.getsockname()[1]}"
        self.services = {LOCKDOWN: self._lockdown, 50001: self._apps, 50002: self._misagent, 50003: self._house,
                         50004: self._heart}
        self.beating = False  # someone answers the heartbeat
        self.listeners = [self.listener]
        self._listen(self.listener, self._mux)
        if at:  # on the home network at this address, while Apple's service does not list it
            self.attached = False
            for port, handler in self.services.items():
                self.listeners.append(socket.create_server((at, port)))
                self._listen(self.listeners[-1], handler)

    def close(self):
        for listener in self.listeners:
            try:
                listener.shutdown(socket.SHUT_RDWR)  # ends the accept() that keeps the port taken
            except OSError:
                pass
            listener.close()

    def _listen(self, listener, handler):
        threading.Thread(target=self._accept, args=(listener, handler), daemon=True).start()

    def _accept(self, listener, handler):
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection, handler), daemon=True).start()

    def _serve(self, connection, handler):
        try:
            if handler in (self._apps, self._misagent, self._house) and not self._reachable():
                return
            handler(connection)
        except (OSError, EOFError, struct.error):
            pass
        finally:
            connection.close()

    @staticmethod
    def _exactly(connection, count):
        data = b""
        while len(data) < count:
            part = connection.recv(count - len(data))
            if not part:
                raise EOFError
            data += part
        return data

    # --- usbmuxd -----------------------------------------------------------------

    def _mux(self, connection):
        while True:
            length, _version, _type, tag = struct.unpack("<IIII", self._exactly(connection, 16))
            request = plistlib.loads(self._exactly(connection, length - 16))
            kind = request["MessageType"]
            port = None
            if kind == "ListDevices":
                answer = {"DeviceList": [self._device()] if self.attached else []}
            elif kind == "ReadPairRecord":
                answer = {"PairRecordData": self._pair_record()}
            elif kind == "Connect":
                port = socket.ntohs(request["PortNumber"])
                answer = {"MessageType": "Result", "Number": 0}
            else:
                answer = {"MessageType": "Result", "Number": 1}
            body = plistlib.dumps(answer)
            connection.sendall(struct.pack("<IIII", len(body) + 16, 1, 8, tag) + body)
            if port is not None:
                if self.drops and port not in (LOCKDOWN, 50004):
                    self.drops -= 1
                    return
                if port in (LOCKDOWN, 50004) or self._reachable():
                    self.services[port](connection)
                return

    def _device(self):
        properties = {"SerialNumber": UDID, "ConnectionType": "USB"}
        if self.wifi:
            properties.update(ConnectionType="Network",
                              NetworkAddress=b"\x10\x02\x00\x00" + socket.inet_aton("192.168.1.23") + bytes(8))
        return {"DeviceID": 7, "MessageType": "Attached", "Properties": properties}

    def _pair_record(self):
        with open(self.cert, "rb") as f, open(self.key, "rb") as g:
            cert, key = f.read(), g.read()
        return plistlib.dumps({"DeviceCertificate": cert, "HostCertificate": cert, "RootCertificate": cert,
                               "HostPrivateKey": key, "RootPrivateKey": key, "SystemBUID": "B", "HostID": "H"})

    # --- the phone's services ----------------------------------------------------

    def _read(self, connection):
        return plistlib.loads(self._exactly(connection, struct.unpack(">I", self._exactly(connection, 4))[0]))

    @staticmethod
    def _write(connection, answer):
        body = plistlib.dumps(answer)
        connection.sendall(struct.pack(">I", len(body)) + body)

    def _lockdown(self, connection):
        facts = {"DeviceName": "Test iPhone", "UniqueDeviceID": UDID, "ProductVersion": "26.2"}
        while True:
            request = self._read(connection)
            kind = request["Request"]
            answer = {"Request": kind}
            if kind == "GetValue":
                answer["Value"] = facts.get(request["Key"]) or self.values[request["Domain"], request["Key"]]
            elif kind == "SetValue":
                self.values[request["Domain"], request["Key"]] = request["Value"]
            elif kind == "StartSession" and self.locked:
                answer["Error"] = "PasswordProtected"
            elif kind == "StartSession":
                answer.update(EnableSessionSSL=True, SessionID="S")
            elif kind == "StartService":
                answer.update(Port=SERVICES[request["Service"]], EnableServiceSSL=False)
            self._write(connection, answer)
            if "SessionID" in answer:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(self.cert, self.key)
                connection = context.wrap_socket(connection, server_side=True)

    def _reachable(self):
        """Over Wi-Fi a real iPhone hangs up on its services while nobody answers its heartbeat."""
        return self.beating or (self.attached and not self.wifi)

    def _heart(self, connection):
        while True:
            self._write(connection, {"Command": "Marco", "Interval": 1})
            assert self._read(connection) == {"Command": "Polo"}
            self.beating = True
            time.sleep(1)

    def _apps(self, connection):
        assert self._read(connection)["Command"] == "Lookup"
        self._write(connection, {"LookupResult": {a: {"CFBundleIdentifier": a} for a in (*self.apps, "com.other")}})

    def _misagent(self, connection):
        request = self._read(connection)
        if request["MessageType"] == "Install":
            self.profiles.append(request["Profile"])
            self._write(connection, {"Status": 0})
        else:
            self._write(connection, {"Status": 0, "Payload": self.profiles})

    def _house(self, connection):
        assert self._read(connection) == {"Command": "VendContainer", "Identifier": BUNDLE}
        self._write(connection, {"Status": "Complete"})
        name = None
        while True:
            _magic, entire, header, number, kind = struct.unpack("<8sQQQQ", self._exactly(connection, 40))
            head = self._exactly(connection, header - 40)
            data = self._exactly(connection, entire - header)
            status = struct.pack("<Q", 0)
            answer = 1
            if kind == 0x0D:
                name, answer, status = head[8:].rstrip(b"\0").decode(), 0x0E, struct.pack("<Q", 1)
                self.files[name] = b""
            elif kind == 0x10:
                self.files[name] += data
            connection.sendall(struct.pack("<8sQQQQ", AFC_MAGIC, 48, 48, number, answer) + status)
