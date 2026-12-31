"""HTTPS for the loopback dashboard. Never modifies a system trust store."""
import datetime as dt
import ipaddress
import os
from pathlib import Path
import ssl
from http.server import ThreadingHTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def local_pair(home):
    folder = home / "tls"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    cert, key = folder / "dashboard.crt", folder / "dashboard.key"
    if cert.exists() or key.exists():
        if not (cert.is_file() and key.is_file()):
            raise ValueError("Incomplete dashboard certificate pair. Restore both files in " + str(folder))
        return cert, key
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nexus Cloud local dashboard")])
    now = dt.datetime.now(dt.timezone.utc)
    leaf = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(private.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=90))
            .add_extension(x509.SubjectAlternativeName([
                x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False),
                           critical=True)
            .sign(private, hashes.SHA256()))
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(private.private_bytes(serialization.Encoding.PEM,
                                        serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    with cert.open("xb") as out:
        out.write(leaf.public_bytes(serialization.Encoding.PEM))
    return cert, key


def context(home):
    cert, key = os.getenv("NEXUS_TLS_CERT"), os.getenv("NEXUS_TLS_KEY")
    if bool(cert) != bool(key):
        raise ValueError("Set both NEXUS_TLS_CERT and NEXUS_TLS_KEY.")
    if not cert:
        cert, key = local_pair(home)
    leaf = x509.load_pem_x509_certificate(Path(cert).read_bytes())
    now = dt.datetime.now(dt.timezone.utc)
    if not leaf.not_valid_before_utc <= now < leaf.not_valid_after_utc:
        raise ValueError("Renew the dashboard certificate at " + str(cert))
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    if ipaddress.ip_address("127.0.0.1") not in names.get_values_for_type(x509.IPAddress):
        raise ValueError("The certificate must cover IP address 127.0.0.1.")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key, password=b"")
    return ctx


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, handler, tls):
        self.tls = tls
        super().__init__(address, handler)

    def process_request_thread(self, request, address):
        # A slow or plaintext connection must not stall the accept loop.
        try:
            request.settimeout(10)
            with self.tls.wrap_socket(request, server_side=True) as secure:
                super().process_request_thread(secure, address)
        except OSError:
            request.close()
