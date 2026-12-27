#!/usr/bin/env python3
"""Reads how much of your Claude limit is left and shows it in the village's power station.

Runs on the computer where you use Claude Code. It asks "claude -p /usage", which uses no tokens.
VILLAGE_URL is the address of the village; the token is in ~/.config/agent-village/token.
Behind Cloudflare Access, put the Client ID and Client Secret on two lines in ~/.config/agent-village/cloudflare.
"""
import json, os, re, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

URL = os.environ.get("VILLAGE_URL", "http://localhost:8095")
TOKEN = Path(os.environ.get("VILLAGE_TOKEN_FILE", "~/.config/agent-village/token")).expanduser()


def claude():
    ext = Path.home().glob(".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude")
    return shutil.which("claude") or str(max(ext, key=lambda p: p.stat().st_mtime))


def read(text):
    def line(name):
        m = re.search(rf"^{name}.*?: (\d+(?:\.\d+)?)% used.*?resets (.+?)(?: \([^)]*\))?$", text, re.M)
        return m and {"left": round(100 - float(m[1])), "resets": re.sub(r", \d{4}", "", m[2])}
    week, session = line(r"Current week \(all models\)"), line("Current session")
    if not week:
        raise ValueError("no weekly limit found; is Claude Code signed in with a subscription?")
    return {"week": week, "session": session}


if __name__ == "__main__":
    out = subprocess.run([claude(), "-p", "/usage", "--output-format", "json", "--no-session-persistence"], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir()).stdout
    battery = read(json.loads(out)["result"])
    head = {"Authorization": "Bearer " + TOKEN.read_text().strip(), "Content-Type": "application/json", "User-Agent": "agent-village"}
    access = TOKEN.with_name("cloudflare")
    if access.exists():
        head["CF-Access-Client-Id"], head["CF-Access-Client-Secret"] = access.read_text().split()
    req = urllib.request.Request(URL + "/api/battery", json.dumps(battery).encode(), head)
    with urllib.request.urlopen(req, timeout=10) as answer:
        if "json" not in answer.headers.get("Content-Type", ""):
            sys.exit("The village answered with a login page: check the Cloudflare keys and the path api/battery")
    print(battery)
