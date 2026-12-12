"""Create a private-IP server identity. No changes to any device trust store."""
import datetime as dt
import ipaddress
import os
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID


def prepare(address, directory):
    ip = ipaddress.IPv4Address(address)
    if not any(ip in ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','127.0.0.0/8')):
        raise ValueError('Use a private Wi-Fi address')
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    public = directory/'public'/'Newcoins-CA.cer'
    public.parent.mkdir(exist_ok=True,mode=0o700)
    key = directory/'server.key'
    leaf = directory/'server.pem'
    if any(f.exists() for f in [public,key,leaf]):
        if not all(f.is_file() for f in [public,key,leaf]):
            raise ValueError('Incomplete identity. Use a new empty folder.')
        return public
    now = dt.datetime.now(dt.timezone.utc)
    def name(label):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,label)])
    ca_name = name('Newcoins local '+str(ip)+' '+os.urandom(3).hex())
    # Single-purpose CA key exists only for this invocation and is never serialized.
    issuer = ec.generate_private_key(ec.SECP256R1())
    server = ec.generate_private_key(ec.SECP256R1())

    def issue(private, ca):
        cert = (x509.CertificateBuilder()
                .serial_number(x509.random_serial_number())
                .subject_name(ca_name if ca else name('Newcoins '+str(ip)))
                .issuer_name(ca_name).public_key(private.public_key())
                .not_valid_before(now-dt.timedelta(minutes=10))
                .not_valid_after(now+dt.timedelta(days=181 if ca else 180))
                .add_extension(x509.BasicConstraints(ca=ca,path_length=0 if ca else None),critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(private.public_key()),critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer.public_key()),critical=False)
                .add_extension(x509.KeyUsage(digital_signature=True,content_commitment=False,key_encipherment=False,
                               data_encipherment=False,key_agreement=False,key_cert_sign=ca,crl_sign=ca,
                               encipher_only=None,decipher_only=None),critical=True))
        if not ca:
            cert = (cert.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]),critical=False)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False))
        return cert.sign(issuer,hashes.SHA256())

    root = issue(issuer,True)
    certificate = issue(server,False)
    with os.fdopen(os.open(key,os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600),'wb') as out:
        out.write(server.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    with leaf.open('xb') as out:
        out.write(certificate.public_bytes(serialization.Encoding.PEM))
    with public.open('xb') as out:
        out.write(root.public_bytes(serialization.Encoding.DER))
    return public


if __name__=='__main__':
    if len(sys.argv)!=3:
        sys.exit('Usage: python app/local_cert.py IPv4 folder')
    file = prepare(sys.argv[1],Path(sys.argv[2]))
    print('Transfer only this public certificate to your own phones:', file)
    print('SHA-256:', x509.load_der_x509_certificate(file.read_bytes()).fingerprint(hashes.SHA256()).hex(':'))
