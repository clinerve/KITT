# Private Windows-to-phone dashboard access

Official setup references: [Tailscale for Windows](https://tailscale.com/docs/install/windows), [Tailscale Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve), and [enabling HTTPS certificates](https://tailscale.com/docs/how-to/set-up-https-certificates).

This guide exposes KITT to your own phone through a private Tailscale network. It does not publish KITT to the public internet and does not require router port-forwarding.

## What must remain online

- The Windows PC must be powered on and connected to the internet.
- MT5 must be open, signed in to the intended Headway or Exness account, and running the KITT EA.
- The KITT API must be running on the PC.
- Tailscale must be connected on both the PC and phone.
- The phone must remain a member of the same private tailnet.

If the PC sleeps, shuts down, MT5 closes, or the internet connection drops, the phone cannot reach the local MT5 terminal through KITT.

## One-time setup

1. Install Tailscale on the Windows PC and phone. Sign both devices in to the same Tailscale account/tailnet.
2. In the Tailscale admin console, enable MagicDNS and HTTPS certificates for the tailnet. Tailscale Serve requires HTTPS certificate support.
3. Configure KITT dashboard credentials in the PC's .env file:
   - DASHBOARD_USERNAME
   - DASHBOARD_PASSWORD (at least 14 characters)
   - DASHBOARD_SESSION_SECRET (at least 32 characters; generate independently from the MT5 bridge secret)
4. Keep KITT bound to loopback. Do not change the API host to 0.0.0.0 for this setup.

## Start KITT on Windows

From PowerShell in the KITT repository, start the API with proxy-header trust limited to the local Tailscale Serve proxy:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1
```

Keep this process running. This local binding prevents direct access to the API port from other network interfaces.

## Publish privately inside your tailnet

In a normal PowerShell window, run:

```powershell
tailscale status
tailscale serve --bg 8000
tailscale serve status
```

Tailscale Serve should display a private HTTPS URL similar to:

```text
https://<windows-device>.<tailnet-name>.ts.net/
```

Open that URL on your phone while Tailscale is connected, then navigate to:

```text
https://<windows-device>.<tailnet-name>.ts.net/dashboard/v2
```

Sign in with the KITT dashboard username and password, not your MT5 credentials. Do not post the generated URL publicly; access is limited to authorized devices/users in your tailnet, and KITT still requires its own login.

## Disable remote access

To stop sharing KITT through Tailscale Serve:

```powershell
tailscale serve off
tailscale serve status
```

## Security boundaries

- Use Tailscale Serve, not Funnel. Serve is limited to your tailnet; Funnel is designed to publish a service to the wider internet.
- Do not expose port 8000, the local MT5 signer, or the MT5 terminal directly to the public internet.
- Keep Tailscale access limited to devices and people you trust. Keep KITT's dashboard password and session secret private.
- The dashboard's HTTPS check relies on Uvicorn trusting forwarded headers only from the local proxy at 127.0.0.1. Do not widen --forwarded-allow-ips to *.
- Tailscale Serve does not keep the Windows PC awake or restart MT5. It provides a private HTTPS route to the local KITT service; it is not a VPS or uptime guarantee.
