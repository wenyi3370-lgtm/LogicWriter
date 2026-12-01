"""Local interactive InstSci entry, isolated by LogicWriter account ID.

Run doctor first, then cnki-login locally to complete login/CAPTCHA yourself.
Profiles stay outside the project, source records and application backups.
"""
import argparse
import hashlib
import os
import subprocess
from pathlib import Path


def profile_root(user_id: str) -> Path:
    if not user_id.strip():
        raise ValueError("LogicWriter user ID is required")
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return base / "LogicWriter" / "instsci" / hashlib.sha256(user_id.encode()).hexdigest()


def runtime() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home() / ".local" / "share")
    return base / "uv" / "tools" / "instsci" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# Patch Config before importing the CLI. Never load the workstation's shared ~/.instsci config.
CHILD = r'''
import sys
from pathlib import Path
import instsci.config as config
root = Path(sys.argv[1]).resolve()
config.DEFAULT_BASE_DIR = root
original_load = config.Config.load.__func__
def load(cls, path=None):
    cfg = original_load(cls, root / "config.json")
    for key, child in {"output_dir":"papers", "cache_dir":"cache", "cookie_path":"cookies.json",
                       "chrome_profile_dir":"chrome-profile", "cnki_profile_dir":"cnki-profile",
                       "wanfang_profile_dir":"wanfang-profile", "private_evidence_dir":"private-evidence",
                       "carsi_cookie_dir":"carsi_cookies"}.items():
        setattr(cfg, key, str(root / child))
    return cfg
config.Config.load = classmethod(load)
from instsci.cli import app
args = sys.argv[2:]
if args[0] == "session-doctor":
    args += ["--browser-profile", str(root / "cnki-profile")]
elif args[0] == "cnki-fetch":
    args += ["--output", str(root / "runs" / "fetch")]
app(args=args)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-id", required=True)
    parser.add_argument("command", choices=["doctor", "session-doctor", "cnki-login", "cnki-fetch"])
    parser.add_argument("--url", default="")
    parser.add_argument("--title", default="")
    args = parser.parse_args()
    root = profile_root(args.user_id)
    python = runtime()
    if not python.is_file():
        parser.error("InstSci isolated uv runtime was not found on this machine")
    command = [args.command]
    if args.command == "doctor":
        command += ["--json"]
    if args.command == "cnki-login" and args.url:
        command += ["--url", args.url]
    if args.command == "cnki-fetch":
        if not args.url or not args.title:
            parser.error("cnki-fetch requires --url and --title to check the actual downloaded paper")
        command += [args.url, "--title", args.title]
    # Local commands inherit the terminal for deliberate human login. No API endpoint launches them.
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in ("API_KEY", "TOKEN", "PASSWORD", "SECRET"))}
    env["PYTHONIOENCODING"] = "utf-8"
    raise SystemExit(subprocess.call([str(python), "-c", CHILD, str(root), *command], env=env))


if __name__ == "__main__":
    main()
