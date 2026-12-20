"""Публикация DDR5 Timing Studio на GitHub (репозиторий и Release с файлами).

Токен не хранится в скрипте: берётся из переменной GITHUB_TOKEN либо из
Git Credential Manager (сохранённые учётные данные github.com).

Пример:
    python tools/github_release.py release --repo urwurw-code/ddr5-timing-studio \
        --tag v2.3 --name "DDR5 Timing Studio 2.3" \
        --asset dist/DDR5TimingStudio_2.3.exe \
        --asset dist/DDR5TimingStudio_v2.3_portable.zip

Исходники публикуются обычным git push (см. README); скрипт создаёт релиз,
загружает в него EXE/ZIP и обновляет описание.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.github.com"


def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    gcm = Path(r"C:\Program Files\Git\ucrt64\bin\git-credential-manager.exe")
    if not gcm.exists():
        raise SystemExit("GITHUB_TOKEN не задан, Git Credential Manager не найден.")
    env = os.environ.copy()
    env["GCM_INTERACTIVE"] = "never"
    p = subprocess.run(
        [str(gcm), "get"], input="protocol=https\nhost=github.com\n\n",
        text=True, capture_output=True, timeout=30, env=env,
    )
    kv = dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)
    token = kv.get("password")
    if p.returncode != 0 or not token:
        raise SystemExit("Не удалось получить токен GitHub из Git Credential Manager.")
    return token


def request(method: str, url: str, token: str, payload=None, *, data: bytes | None = None, content_type: str = "application/json"):
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "User-Agent": "DDR5TimingStudio-GitHubRelease",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if data is None and payload is not None:
        data = json.dumps(payload).encode("utf-8")
    if data is not None:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=1800) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {"message": raw.decode("utf-8", "replace")[:500]}
        return exc.code, body


def ensure_repo(token: str, repo: str, private: bool = False) -> dict:
    status, data = request("GET", f"{API}/repos/{repo}", token)
    if status == 200:
        return data
    if status != 404:
        raise SystemExit(f"GitHub GET repo: HTTP {status}: {data.get('message', data)}")
    owner, _, name = repo.partition("/")
    status, me = request("GET", f"{API}/user", token)
    if status != 200:
        raise SystemExit(f"GitHub GET user: HTTP {status}: {me.get('message', me)}")
    if me.get("login", "").lower() != owner.lower():
        raise SystemExit(f"Репозиторий {repo} не найден; автоматически создать можно только в своём аккаунте ({me.get('login')}).")
    status, data = request("POST", f"{API}/user/repos", token, {
        "name": name,
        "description": "DDR5 Timing Studio — редактор SPD DDR5: XMP 3.0 и AMD EXPO, автопересчёт таймингов, Kingbank/AGESA fix, база профилей, темы",
        "private": private,
        "has_issues": True,
        "has_wiki": False,
        "auto_init": False,
    })
    if status != 201:
        raise SystemExit(f"GitHub create repo: HTTP {status}: {data.get('message', data)}")
    return data


def ensure_release(token: str, repo: str, tag: str, name: str, body: str, target: str = "main") -> dict:
    status, data = request("GET", f"{API}/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}", token)
    if status == 200:
        return data
    status, data = request("POST", f"{API}/repos/{repo}/releases", token, {
        "tag_name": tag,
        "target_commitish": target,
        "name": name,
        "body": body,
        "draft": False,
        "prerelease": False,
        "generate_release_notes": False,
    })
    if status != 201:
        raise SystemExit(f"GitHub create release: HTTP {status}: {data.get('message', data)}")
    return data


def upload_assets(token: str, repo: str, release: dict, assets: list[Path]) -> None:
    release_id = release["id"]
    existing = {a["name"]: a for a in release.get("assets", [])}
    for path in assets:
        path = path.resolve()
        if not path.is_file():
            raise SystemExit(f"Файл для релиза не найден: {path}")
        old = existing.get(path.name)
        if old is not None:
            if old.get("size") == path.stat().st_size:
                print(f"уже загружен: {path.name} ({old.get('browser_download_url')})")
                continue
            request("DELETE", f"{API}/repos/{repo}/releases/assets/{old['id']}", token)
        qs = urllib.parse.urlencode({"name": path.name})
        url = f"https://uploads.github.com/repos/{repo}/releases/{release_id}/assets?{qs}"
        print(f"загрузка {path.name} ({path.stat().st_size / 1048576:.1f} МБ)…")
        with path.open("rb") as fh:
            status, data = request("POST", url, token, data=fh.read(), content_type="application/octet-stream")
        if status not in (200, 201):
            raise SystemExit(f"GitHub upload {path.name}: HTTP {status}: {data.get('message', data)}")
        print(f"  готово: {data.get('browser_download_url')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_repo = sub.add_parser("ensure-repo")
    p_repo.add_argument("--repo", required=True)
    p_repo.add_argument("--private", action="store_true")
    p_rel = sub.add_parser("release")
    p_rel.add_argument("--repo", required=True)
    p_rel.add_argument("--tag", required=True)
    p_rel.add_argument("--name", required=True)
    p_rel.add_argument("--notes", default="")
    p_rel.add_argument("--notes-file", default="")
    p_rel.add_argument("--target", default="main")
    p_rel.add_argument("--asset", action="append", default=[])
    p_rel.add_argument("--private", action="store_true")
    args = parser.parse_args(argv)
    token = get_token()
    if args.cmd == "ensure-repo":
        repo = ensure_repo(token, args.repo, args.private)
        print("repo:", repo["html_url"])
        return 0
    ensure_repo(token, args.repo, args.private)
    body = Path(args.notes_file).read_text(encoding="utf-8") if args.notes_file else args.notes
    release = ensure_release(token, args.repo, args.tag, args.name, body, args.target)
    upload_assets(token, args.repo, release, [Path(a) for a in args.asset])
    print("release:", release.get("html_url"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
