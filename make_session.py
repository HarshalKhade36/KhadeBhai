#!/usr/bin/env python3
"""Create the session file that orb_algo.py --live needs.

Run this on your own machine, on the connection with the static IP you have
whitelisted in the Kotak Neo app.

It does Kotak's two-step login itself: the TOTP first, then the MPIN. Nothing
to install, Python 3.9 or newer, standard library only.

Your MPIN is typed at a prompt, is not echoed, is not written anywhere and is
not stored. The two tokens it writes are what the order endpoints need. They
usually die at logout or at the end of the trading day, so run this each
morning before you want live orders.

    python make_session.py --token-file token.txt
"""

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime

BASE = "https://mis.kotaksecurities.com"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
FIN_KEY = "neotradeapi"


def post(path, headers, body, secret=None):
    hdrs = {
        "User-Agent": BROWSER_UA,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    hdrs.update(headers)
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(), headers=hdrs, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        hint = ""
        if exc.code in (401, 403, 424):
            hint = (" The API access token is wrong or has expired: copy a fresh one "
                    "from the Neo app.")
        raise SystemExit("HTTP %d from %s. %s%s" % (exc.code, path, summarise(raw, secret), hint))
    except urllib.error.URLError as exc:
        raise SystemExit("Could not reach %s: %s" % (BASE + path, exc))
    try:
        return json.loads(raw)
    except ValueError:
        raise SystemExit("Kotak did not answer with JSON: %s" % raw[:300])


def summarise(raw, secret=None):
    """A failure message that never carries the token back to the screen."""
    try:
        d = json.loads(raw)
    except ValueError:
        return raw[:200]
    bits = []
    for key in ("message", "error", "errorDescription", "desc", "fault", "status", "stCode"):
        if isinstance(d, dict) and d.get(key):
            v = d[key]
            bits.append("%s: %s" % (key, v if isinstance(v, str) else json.dumps(v)[:200]))
    msg = "; ".join(bits) or "no message in the response"
    if secret and secret in msg:
        msg = msg.replace(secret, "<your token>")
    return msg


def main():
    ap = argparse.ArgumentParser(description="Create the Kotak session file live mode needs.")
    ap.add_argument("--token-file", help="file holding the API access token")
    ap.add_argument("--out", default="~/.orb_algo/session.json",
                    help="where to write the session (default ~/.orb_algo/session.json)")
    args = ap.parse_args()

    if args.token_file:
        p = os.path.expanduser(args.token_file)
        if not os.path.exists(p):
            raise SystemExit("No token file at %s." % p)
        token = open(p).read().strip()
    else:
        token = input("API access token (Neo app > Trade API, same one the algo uses): ").strip()
    if not token:
        raise SystemExit("No token, stopping.")

    mobile = input("Registered mobile with the country code, like +91-XXXXXXXXXX: ").strip()
    ucc = input("UCC / client code: ").strip()
    totp = input("6-digit TOTP right now: ").strip()
    if not (mobile and ucc and totp):
        raise SystemExit("Mobile, UCC and TOTP are all needed.")

    first = post(
        "/login/1.0/tradeApiLogin",
        {"Authorization": token, "neo-fin-key": FIN_KEY},
        {"mobileNumber": mobile, "ucc": ucc, "totp": totp},
        secret=token,
    )
    data = (first or {}).get("data") or {}
    if not data.get("token") or not data.get("sid"):
        raise SystemExit(
            "TOTP login failed. %s\n"
            "If that mentions the consumer key, the API access token is wrong or "
            "has expired: copy a fresh one from the Neo app." % summarise(json.dumps(first), token)
        )

    mpin = getpass.getpass("MPIN (not echoed, never stored): ").strip()
    if not mpin:
        raise SystemExit("No MPIN, stopping.")

    second = post(
        "/login/1.0/tradeApiValidate",
        {"Authorization": token, "sid": data["sid"], "Auth": data["token"],
         "neo-fin-key": FIN_KEY},
        {"mpin": mpin},
        secret=token,
    )
    done = (second or {}).get("data") or {}
    if not done.get("token") or not done.get("sid"):
        raise SystemExit(
            "MPIN check failed. %s\n"
            "If that says the session is invalid, the TOTP had already expired: "
            "run it again with a fresh code." % summarise(json.dumps(second), token)
        )

    out = {
        "sid": done["sid"],
        "auth": done["token"],
        "base_url": done.get("baseUrl") or BASE,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    path = os.path.expanduser(args.out)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(out, fh, indent=2)
    print("Wrote %s, readable by your Windows account only." % path)
    print("Nothing was printed to the screen. Now run:")
    print("  python orb_algo.py --live --token-file %s --session-file %s"
          % (args.token_file or "token.txt", path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
