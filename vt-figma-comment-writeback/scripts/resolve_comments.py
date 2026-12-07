#!/usr/bin/env python3
"""批量将 Figma 评论标记为 resolved（官方 API 不支持，走网页内部 API）。

固定流程：
  1. 预检依赖（playwright / pycryptodome / sqlite3 / Chrome profile / keychain）。
  2. 从本机 Chrome 的 Cookies 库做一致性快照（sqlite3 .backup），用
     keychain「Chrome Safe Storage」密钥解密 figma.com 会话 cookie
     （Chrome v10 方案；自动尝试 v20；剥离 16 字节头 + PKCS7 unpad + unquote）。
  3. Playwright 启动全新临时 profile，注入 cookie，访问 figma.com 验证登录
     （INITIAL_OPTIONS.user_data），未登录则退出码 2。
  4. 在页面上下文对清单中的每个评论 ID 调用内部 API：
     PUT https://www.figma.com/api/file/{key}/comments/{id}
     body {"resolved_at": <ISO 时间>}（credentials: include）。
     失败自动重试 1 次。
  5. 验证：内部 API 复查匹配数；--verify-rest 时用 REST PAT 交叉验证。
  6. 清理：删除临时 profile 与 cookie 快照（任何情况下都不打印 cookie 值）。

用法：
  python3 resolve_comments.py <file_key> <ids_file> [--verify-rest] [--headless] [--keep-profile] [--setup-token]

  ids_file   每行一个评论 ID（线程根评论 ID，一次一行为佳）。
  --verify-rest  用 ~/.codex/API_Tokens/tokens.csv 中 app=figma 的 PAT 做 REST 交叉验证。
  --headless  Playwright 无头模式（有头为默认，更稳）。
  --keep-profile  保留临时 profile（默认删除；仅在排查时使用）。
  --setup-token  交互录入 Figma PAT 并存储（初次运行/失效时使用；不回显）。

凭据：REST 步骤需要的 Figma PAT 存放在 ~/.codex/API_Tokens/tokens.csv（0600），
初次由 --setup-token 交互提供并写入，后续自动读写；脚本不打印任何 token/cookie 值。

退出码：
  0  全部 resolve 成功且验证通过
  1  部分/全部失败（明细已打印）
  2  会话无效或前置检查失败

边界：只 resolve 清单中的 ID；只在本机运行（依赖本机 Chrome 登录态与 keychain）。
"""

import argparse
import asyncio
import datetime
import getpass
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse

from Crypto.Cipher import AES
from playwright.async_api import async_playwright


CHROME_PROFILE = os.path.expanduser(
    "~/Library/Application Support/Google/Chrome/Default"
)
KEYCHAIN_SERVICE = "Chrome Safe Storage"
TOKEN_CSV = os.path.expanduser("~/.codex/API_Tokens/tokens.csv")
COOKIE_NAMES = [
    "__Host-figma.authn",
    "__Host-figma.authn.mac",
    "__Host-figma.authn-state",
    "__Host-figma.did",
    "figma.session",
    "pref",
    "recent_user_data",
    "AWSALB",
    "AWSALBCORS",
    "AWSALBTG",
    "AWSALBTGCORS",
    "_clck",
]


def decrypt_value(enc: bytes, key: bytes) -> str:
    """Chrome cookie 解密：v20(GCM) 或 v10(CBC)。v10 明文含 16 字节头 + PKCS7 填充。"""
    if enc.startswith(b"v20"):
        k = hashlib.sha256(key).digest()[:16]
        nonce, ct = enc[3:15], enc[15:]
        pt = AES.new(k, AES.MODE_GCM, nonce=nonce).decrypt(ct)
    elif enc.startswith(b"v10"):
        k = hashlib.pbkdf2_hmac("sha1", key, b"saltysalt", 1003, 16)
        iv, ct = enc[3:19], enc[19:]
        pt = AES.new(k, AES.MODE_CBC, iv).decrypt(ct)
        pt = pt[16:]  # 16-byte header prefix
        pad = pt[-1]
        if 1 <= pad <= 16:
            pt = pt[:-pad]  # PKCS7 unpad
    else:
        raise ValueError("unknown chrome cookie version: %r" % enc[:3])
    return urllib.parse.unquote(pt.decode())


# --- Figma PAT 凭据管理：初次由用户提供并存储，后续读写 ---

def read_figma_token():
    """从本机凭据库读取 figma PAT；不存在返回 None。"""
    if not os.path.exists(TOKEN_CSV):
        return None
    for line in open(TOKEN_CSV):
        parts = line.strip().split(",")
        if len(parts) >= 2 and parts[0] == "figma":
            return parts[1]
    return None


def figma_token_valid(token):
    """REST /v1/me 校验 token；200 视为有效。"""
    r = subprocess.run(
        ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
         "-H", "X-Figma-Token: %s" % token, "https://api.figma.com/v1/me"],
        capture_output=True,
        text=True,
    )
    return r.stdout.strip() == "200"


def store_figma_token(token):
    """写入/更新凭据库 figma 行；目录 0700、文件 0600。"""
    d = os.path.dirname(TOKEN_CSV)
    os.makedirs(d, exist_ok=True)
    os.chmod(d, 0o700)
    kept = []
    if os.path.exists(TOKEN_CSV):
        kept = [l for l in open(TOKEN_CSV).read().splitlines() if not l.startswith("figma,")]
    kept.append(
        "figma,%s,%s,%s"
        % (token, "Figma PAT for comment writeback", datetime.date.today().isoformat())
    )
    open(TOKEN_CSV, "w").write("\n".join(kept) + "\n")
    os.chmod(TOKEN_CSV, 0o600)


def ensure_figma_token(interactive=True):
    """返回有效 figma PAT；缺失/失效时按 interactive 策略处理。"""
    token = read_figma_token()
    if token and figma_token_valid(token):
        return token
    if not interactive or not sys.stdin.isatty():
        raise RuntimeError(
            "figma PAT missing or invalid: run with --setup-token (interactive), "
            "or add an 'app=figma' row to %s" % TOKEN_CSV
        )
    token = getpass.getpass("Figma personal access token: ").strip()
    if not token or not figma_token_valid(token):
        raise RuntimeError("token validation failed (check scope File content: read+write)")
    store_figma_token(token)
    print("TOKEN_STORED: %s" % TOKEN_CSV)
    return token


def preflight():
    errors = []
    if not shutil.which("sqlite3"):
        errors.append("sqlite3 CLI not found")
    if not os.path.isdir(CHROME_PROFILE):
        errors.append("Chrome profile not found: %s" % CHROME_PROFILE)
    try:
        subprocess.run(
            ["security", "find-generic-password", "-w", "-s", KEYCHAIN_SERVICE],
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception:
        errors.append("keychain item not found: %s" % KEYCHAIN_SERVICE)
    try:
        import playwright  # noqa: F401
    except ImportError:
        errors.append("playwright missing: pip install --user --trusted-host pypi.org --trusted-host files.pythonhosted.org playwright")
    try:
        from Crypto.Cipher import AES  # noqa: F401
    except ImportError:
        errors.append("pycryptodome missing: pip install --user --trusted-host pypi.org --trusted-host files.pythonhosted.org pycryptodome")
    return errors


def extract_cookies():
    """从 Chrome 快照解密目标 cookie；返回 [(name, value, domain, path, secure, httponly)]。"""
    snap = tempfile.mktemp(suffix=".db", prefix="figma_cookies_")
    try:
        subprocess.run(
            ["sqlite3", os.path.join(CHROME_PROFILE, "Cookies"), ".backup '%s'" % snap],
            check=True,
            capture_output=True,
        )
        pw = subprocess.run(
            ["security", "find-generic-password", "-w", "-s", KEYCHAIN_SERVICE],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.rstrip("\n")
        key = pw.encode()
        con = sqlite3.connect(snap)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """
            SELECT host_key, name, path, encrypted_value, is_secure, is_httponly
            FROM cookies
            WHERE (host_key = 'www.figma.com' AND name IN (%s))
               OR (host_key = '.figma.com' AND name IN ('_clck','_ga'))
            """
            % ",".join("?" * len(COOKIE_NAMES)),
            COOKIE_NAMES,
        ).fetchall()
        out = []
        for r in rows:
            try:
                value = decrypt_value(bytes(r["encrypted_value"]), key)
            except Exception as e:
                print("DECRYPT_FAIL %s %s: %s" % (r["host_key"], r["name"], str(e)[:80]), file=sys.stderr)
                continue
            value = "".join(ch for ch in value if ord(ch) >= 32)
            out.append(
                {
                    "name": r["name"],
                    "value": value,
                    "domain": r["host_key"],
                    "path": r["path"],
                    "secure": bool(r["is_secure"]),
                    "httpOnly": bool(r["is_httponly"]),
                }
            )
        if not any(c["name"].startswith("__Host-figma.authn") for c in out):
            raise RuntimeError("__Host-figma.authn cookie not found or undecryptable")
        return out
    finally:
        if os.path.exists(snap):
            os.remove(snap)


RESOLVE_JS = r"""
async (arg) => {
  const ids = arg.ids, key = arg.key;
  const out = [];
  for (const id of ids) {
    let lastErr = null;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const resp = await fetch(`https://www.figma.com/api/file/${key}/comments/${id}`, {
          method: 'PUT',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ resolved_at: new Date().toISOString() })
        });
        const j = await resp.json();
        if (resp.ok && !j.error) { out.push({ id, ok: true }); lastErr = null; break; }
        lastErr = (j.reason || j.message || `HTTP ${resp.status}`);
      } catch (e) { lastErr = String(e).slice(0, 80); }
      if (attempt === 0) await new Promise(r => setTimeout(r, 800));
    }
    if (lastErr) out.push({ id, ok: false, err: lastErr });
  }
  return out;
}
"""

VERIFY_JS = r"""
async (arg) => {
  const resp = await fetch(`https://www.figma.com/api/file/${arg.key}/comments`, { credentials: 'include' });
  const j = await resp.json();
  return (j.meta || []).filter(c => c.resolved_at).map(c => c.id);
}
"""


async def run(args):
    ids = [x.strip() for x in open(args.ids_file) if x.strip()]
    if not ids:
        print("ids file is empty", file=sys.stderr)
        return 1
    print("TARGET_IDS: %d" % len(ids))

    cookies = extract_cookies()
    print("COOKIES_EXTRACTED: %d (%s)" % (len(cookies), ",".join(c["name"] for c in cookies)))

    profile = tempfile.mkdtemp(prefix="figma_resolve_")
    try:
        async with async_playwright() as p:
            ctx = await p.chromium.launch_persistent_context(
                user_data_dir=profile,
                channel="chrome",
                headless=args.headless,
                args=["--no-first-run", "--disable-default-apps", "--disable-extensions"],
                viewport={"width": 1440, "height": 900},
            )
            await ctx.add_cookies(cookies)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto("https://www.figma.com/", wait_until="domcontentloaded", timeout=60000)

            user = None
            for _ in range(45):
                try:
                    user = await page.evaluate("window.INITIAL_OPTIONS?.user_data || null")
                    if user:
                        break
                except Exception:
                    pass
                await page.wait_for_timeout(1000)
            if not user:
                print("LOGIN_FAILED: figma.com session invalid (cookie expired or logged out)", file=sys.stderr)
                await ctx.close()
                return 2
            print("LOGGED_IN: %s" % user.get("handle", "?"))

            results = await page.evaluate(RESOLVE_JS, {"ids": ids, "key": args.file_key})
            ok = [r for r in results if r["ok"]]
            fail = [r for r in results if not r["ok"]]
            print("RESOLVED: %d FAILED: %d" % (len(ok), len(fail)))
            for r in fail:
                print("FAIL: %s %s" % (r["id"], r.get("err", "?")), file=sys.stderr)

            resolved = await page.evaluate(VERIFY_JS, {"key": args.file_key})
            match = len(set(resolved) & set(ids))
            print("VERIFY_INTERNAL_MATCH: %d/%d" % (match, len(ids)))
            await ctx.close()

            if args.verify_rest:
                rest_resolved = verify_rest(args.file_key, ids)
                print("VERIFY_REST_MATCH: %d/%d" % (rest_resolved, len(ids)))
                if rest_resolved < len(ids):
                    return 1
            return 0 if not fail and match == len(ids) else 1
    finally:
        if not args.keep_profile and os.path.isdir(profile):
            shutil.rmtree(profile, ignore_errors=True)


def verify_rest(file_key, ids):
    try:
        token = ensure_figma_token(interactive=False)
    except RuntimeError as e:
        print("REST_VERIFY_SKIPPED: %s" % e, file=sys.stderr)
        return 0
    out = subprocess.run(
        ["curl", "-sS", "-H", "X-Figma-Token: %s" % token,
         "https://api.figma.com/v1/files/%s/comments" % file_key],
        capture_output=True,
        text=True,
    )
    try:
        data = json.loads(out.stdout)
    except Exception:
        print("REST_VERIFY_ERROR: bad response", file=sys.stderr)
        return 0
    by_id = {c["id"]: c for c in data.get("comments", [])}
    return sum(1 for i in ids if by_id.get(i) and by_id[i].get("resolved_at"))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("file_key", help="Figma file key")
    ap.add_argument("ids_file", help="file with one comment id per line")
    ap.add_argument("--verify-rest", action="store_true", help="cross-check via REST API")
    ap.add_argument("--headless", action="store_true", help="headless browser (default headed)")
    ap.add_argument("--keep-profile", action="store_true", help="keep temp browser profile")
    ap.add_argument("--setup-token", action="store_true",
                    help="interactively provide/refresh the Figma PAT and store it")
    args = ap.parse_args()

    if args.setup_token:
        try:
            ensure_figma_token(interactive=True)
            return 0
        except RuntimeError as e:
            print("SETUP_TOKEN_FAIL: %s" % e, file=sys.stderr)
            return 2

    errors = preflight()
    if errors:
        for e in errors:
            print("PREFLIGHT_FAIL: %s" % e, file=sys.stderr)
        return 2
    try:
        return asyncio.run(run(args))
    except Exception as e:
        print("FATAL: %s" % str(e)[:200], file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
