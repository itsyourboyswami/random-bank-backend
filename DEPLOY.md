# Deploying the Random Bank demo backend on AWS EC2

**Demo only.** No real money or bank. Before exposing it, read the security note.

## Security first (read this)

This server has **no authentication**. `/deposit`, `/balance`, and especially
`/flagged` (which returns retained check images containing account / MICR numbers)
are open to anyone who can reach the port. Do **not** leave port 8000 open to
`0.0.0.0/0`.

In your EC2 **Security Group**, add an inbound rule for TCP 8000 restricted to
**your own IP only** (AWS offers a "My IP" option), or to your phone's mobile IP.
Keep it off the public internet. For anything beyond a demo, put it behind HTTPS
(a reverse proxy like Caddy/Nginx) and add an API token.

## Run it on the instance

SSH in, then:

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip tesseract-ocr
git clone https://github.com/<your-username>/random-bank-backend.git
cd random-bank-backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python server.py            # listens on 0.0.0.0:8000
```

It prints the address to use. From the phone, point the app at
`http://<EC2-PUBLIC-IP>:8000` (only works if your Security Group allows your IP).

### Keep it running after you log out

```bash
# quick: run in the background
nohup python server.py > server.log 2>&1 &

# or a proper service
sudo tee /etc/systemd/system/randombank.service >/dev/null <<'EOF'
[Unit]
Description=Random Bank demo backend
After=network.target
[Service]
WorkingDirectory=/home/ubuntu/random-bank-backend
ExecStart=/home/ubuntu/random-bank-backend/.venv/bin/python server.py
Restart=on-failure
User=ubuntu
[Install]
WantedBy=multi-user.target
EOF
sudo systemctl enable --now randombank
```

## Note on the phone app and HTTP

The Android app allows cleartext HTTP so it can reach a LAN server. Reaching a
public EC2 over plain HTTP works too, but credentials/images travel unencrypted —
another reason to restrict the Security Group and move to HTTPS for real use.
