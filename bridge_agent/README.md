# KITT MT5 bridge
## Local signer (Windows)
1. Keep `LIVE_BRIDGE_SHARED_SECRET` in the KITT root `.env`; never paste it into EA inputs.
2. Install: `python -m pip install -r bridge_agent/python/requirements.txt`
3. From the KITT repository root run: `python bridge_agent/python/kitt_local_signer.py`
4. It binds only to `127.0.0.1:8765`, reads the active account through MetaTrader5, recognizes Headway/Exness, checks heartbeat identity and restricts execution signing to MT5 demo accounts.
5. The EA should send signed requests to the KITT API (normally `http://127.0.0.1:8000`) after obtaining headers from the local signer.

The first integration test must remain telemetry-only; keep every EA execution switch disabled. The backend HMAC secret is not embedded in the EA. Loopback is not a strong boundary against other processes running as the same Windows user; do not expose port 8765 to the network.
