"""gamevh_access.py — truy cập gamevh.net khi DNS nội bộ bị trỏ 127.0.0.1.

Cơ chế:
  1. Resolve IP thật qua DNS-over-HTTPS (dns.google) — tránh resolver nội bộ.
  2. Monkeypatch socket.getaddrinfo để mọi kết nối tới gamevh.net dùng IP đó
     nhưng vẫn giữ SNI/Host = gamevh.net (TLS hợp lệ).
  3. requests.Session dùng cookie jar để giữ JSESSIONID.

Dùng:
  python3 gamevh_access.py login nguyen066 nhat123456
  python3 gamevh_access.py session
"""
import json
import os
import socket
import ssl
import sys
import urllib.request

REAL_IP = None
REAL_HOSTS = ("gamevh.net", "vh.game8.io", "game8.io", "vh9.me")


def resolve_via_doh(hostname: str) -> str:
    """Resolve A record bằng DNS-over-HTTPS (dns.google), không dùng resolver hệ thống."""
    url = f"https://dns.google/resolve?name={hostname}&type=A"
    req = urllib.request.Request(url, headers={"accept": "application/dns-json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode())
    for ans in data.get("Answer", []):
        if ans.get("type") == 1:
            return ans["data"]
    raise RuntimeError(f"no A record for {hostname}: {data}")


def install_dns_patch():
    """Ép getaddrinfo trả IP thật cho các host gamevh, giữ hostname để TLS đúng."""
    global REAL_IP
    REAL_IP = resolve_via_doh("gamevh.net")
    orig_getaddrinfo = socket.getaddrinfo

    def patched(host, port, family=0, type=0, proto=0, flags=0):
        if host in REAL_HOSTS:
            host = REAL_IP
        return orig_getaddrinfo(host, port, family, type, proto, flags)

    socket.getaddrinfo = patched
    return REAL_IP


def make_session():
    import requests
    s = requests.Session()
    s.verify = False
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    return s


def login(user, password, out_json=None):
    ip = install_dns_patch()
    print(f"[dns] gamevh.net -> {ip}")
    s = make_session()
    base = "https://gamevh.net"
    r = s.get(base + "/", timeout=30)
    print(f"[get] / -> {r.status_code} len={len(r.text)}")
    # form login của gamevh: /login.jsp với #USER_NAME, #PASSWORD, nút #LOGIN
    r = s.get(base + "/login.jsp", timeout=30)
    print(f"[get] /login.jsp -> {r.status_code} len={len(r.text)}")
    if 'USER_NAME' not in r.text and 'login' not in r.text.lower():
        print("[warn] không thấy form login")
    r = s.post(base + "/login.jsp",
               data={"USER_NAME": user, "PASSWORD": password,
                     "AUTO_LOGIN": "true", "LOGIN": "Đăng nhập", "redirect": "/"},
               headers={"Referer": base + "/login.jsp"}, timeout=30, allow_redirects=True)
    print(f"[post] login -> {r.status_code} url={r.url} len={len(r.text)}")
    ok = ('USER_NAME' not in r.text)
    print(f"[login] {'OK' if ok else 'FAIL (còn form login)'}")
    cookies = s.cookies.get_dict()
    print(f"[cookies] {list(cookies.keys())}")
    data = {"nick": user, "saved_at": __import__("time").time(),
            "cookies": [{"name": c.name, "value": c.value, "domain": c.domain,
                         "path": c.path} for c in s.cookies],
            "cookies_dict": cookies}
    if out_json:
        with open(out_json, "w") as f:
            json.dump(data, f, indent=1)
        print(f"[save] {out_json}")
    return s, data


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "login"
    if cmd == "login":
        u = sys.argv[2] if len(sys.argv) > 2 else "nguyen066"
        p = sys.argv[3] if len(sys.argv) > 3 else "nhat123456"
        out = sys.argv[4] if len(sys.argv) > 4 else "gamevh_session.json"
        login(u, p, out)
    elif cmd == "session":
        install_dns_patch()
        s = make_session()
        r = s.get("https://gamevh.net/", timeout=30)
        print(r.status_code, len(r.text))
        print(s.cookies.get_dict())
