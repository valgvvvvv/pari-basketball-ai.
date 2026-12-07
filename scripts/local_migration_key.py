"""One-device encrypted settings migration. Never prints secret material."""
import argparse
import json
from pathlib import Path
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import rsa, padding

p=argparse.ArgumentParser();p.add_argument('mode',choices=['init','decrypt']);p.add_argument('folder',type=Path);p.add_argument('--ciphertext',type=Path);p.add_argument('--output',type=Path)
a=p.parse_args();a.folder.mkdir(parents=True,exist_ok=True)
private=a.folder/'migration-private.pem';public=a.folder/'migration-public.pem'
if a.mode=='init':
    if private.exists():raise SystemExit('Existing migration key retained; choose another folder')
    key=rsa.generate_private_key(public_exponent=65537,key_size=4096)
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    print('Migration key generated; public key only may be uploaded')
else:
    key=serialization.load_pem_private_key(private.read_bytes(),password=None)
    raw=key.decrypt(a.ciphertext.read_bytes(),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    data=json.loads(raw)
    if not data.get('SIGNAL_BOT_TOKEN') or not str(data.get('SIGNAL_CHAT_ID','')).lstrip('-').isdigit():raise SystemExit('Invalid migrated settings')
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(data),encoding='utf-8')
    print('Telegram settings decrypted locally; no values logged')
