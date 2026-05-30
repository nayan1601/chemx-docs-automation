"""Generate a self-signed TLS certificate for serving ChemX over HTTPS.

This replaces the need for Caddy (or any external reverse proxy).  Streamlit
serves HTTPS directly when pointed at a cert + key file:

    streamlit run ... --server.sslCertFile cert.pem --server.sslKeyFile key.pem

Why self-signed?  For an internal SMB tool a self-signed certificate gives you
encrypted traffic with zero external dependencies and zero downloads -- it uses
the ``cryptography`` library that ChemX already installs.  Browsers will show a
one-time "not trusted" warning; you can either click through it, or (better)
install the generated cert into the Trusted Root store on the office machines
so the warning disappears (see TLS section of the Windows setup guide).

If you have a REAL certificate (from your domain provider, or from win-acme /
Let's Encrypt), you do NOT need this script -- just point the launcher at your
real cert.pem and key.pem instead.

Usage:
    python scripts/make_self_signed_cert.py --host erp2.chemx.co.in
    python scripts/make_self_signed_cert.py --host erp2.chemx.co.in --ip 103.178.154.204

Outputs (under secrets/, which is gitignored):
    secrets/tls_cert.pem
    secrets/tls_key.pem
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transaction_docs.config import SECRETS_DIR  # noqa: E402


def _build_san_list(host: str, extra_ips: list[str]):
    from cryptography import x509
    sans = [x509.DNSName(host)]
    # Always include localhost + loopback so local testing works too
    sans.append(x509.DNSName("localhost"))
    for ip in ["127.0.0.1", *extra_ips]:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            print(f"  (skipping invalid IP: {ip})")
    return sans


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a self-signed TLS cert")
    parser.add_argument("--host", default="erp2.chemx.co.in",
                        help="Primary hostname for the certificate")
    parser.add_argument("--ip", action="append", default=[],
                        help="Extra IP address(es) to include (repeatable)")
    parser.add_argument("--days", type=int, default=825,
                        help="Validity in days (default 825 = max browsers accept)")
    parser.add_argument("--out-dir", default=str(SECRETS_DIR),
                        help="Output directory (default: secrets/)")
    args = parser.parse_args(argv)

    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        print("ERROR: the 'cryptography' package is required but not installed.",
              file=sys.stderr)
        print("Run install first (it is in requirements.txt).", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cert_path = out_dir / "tls_cert.pem"
    key_path = out_dir / "tls_key.pem"

    print(f"Generating self-signed certificate for: {args.host}")
    if args.ip:
        print(f"  extra IPs: {', '.join(args.ip)}")

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "IN"),
        x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "Gujarat"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ChemX Speciality Chemicals"),
        x509.NameAttribute(NameOID.COMMON_NAME, args.host),
    ])

    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=args.days))
        .add_extension(
            x509.SubjectAlternativeName(_build_san_list(args.host, args.ip)),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None), critical=True,
        )
        .sign(key, hashes.SHA256())
    )

    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )

    # Lock down the key file on POSIX; on Windows the secrets/ ACL handles it.
    try:
        import os
        import stat as _stat
        if os.name != "nt":
            os.chmod(key_path, _stat.S_IRUSR | _stat.S_IWUSR)
    except OSError:
        pass

    print(f"\nWrote:\n  cert: {cert_path}\n  key:  {key_path}")
    print(f"Valid for {args.days} days (until "
          f"{(now + dt.timedelta(days=args.days)).date()}).")
    print("\nNext: start ChemX with HTTPS using these files (the launcher does "
          "this automatically when the cert exists).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
