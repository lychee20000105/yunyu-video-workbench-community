import ipaddress
import json
import os
import socket
from pathlib import Path

from yunyu_shortvideo_factory.llm import _canonical_openai_api_base, _post_openai_chat


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    settings_path = ROOT / "data" / "settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8-sig")) if settings_path.exists() else {}
    api_base = str(settings.get("llm_api_base") or "")
    model = str(settings.get("llm_model") or "")
    api_key = str(settings.get("llm_api_key") or "")
    if not api_key:
        raise RuntimeError("DeepSeek API key is not configured in local settings.")
    print("api_base", api_base)
    print("canonical_base", _canonical_openai_api_base(api_base))
    print("model", model)
    print("api_key_set", bool(api_key))
    ips = _resolve_ips("api.deepseek.com")
    print("resolved_ips", ",".join(ips) if ips else "none")
    if any(_is_fake_ip(ip) for ip in ips):
        print("route_warning", "api.deepseek.com resolves to 198.18.x.x fake-ip; local Mihomo/TUN/proxy routing is in use.")
    calls = int(os.getenv("YUNYU_DEEPSEEK_VERIFY_CALLS", "3"))
    failures: list[str] = []
    for index in range(calls):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": f"只回复OK {index + 1}"}],
            "temperature": 0.1,
            "max_tokens": 8,
        }
        try:
            response = _post_openai_chat(api_base, api_key, payload, timeout=30)
            data = response.json()
            assert data.get("choices"), "missing choices"
            print(f"call_{index + 1}", response.status_code, str(data.get("model") or "")[:80])
        except Exception as exc:
            failures.append(f"call_{index + 1}: {type(exc).__name__}: {str(exc)[:180]}")
            print(failures[-1])
    if failures:
        raise RuntimeError(f"DeepSeek route verification failed: {len(failures)}/{calls}")
    print("OK")


def _resolve_ips(hostname: str) -> list[str]:
    try:
        records = socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return []
    ips: list[str] = []
    for record in records:
        ip = str(record[4][0])
        if ip not in ips:
            ips.append(ip)
    return ips


def _is_fake_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network("198.18.0.0/15")
    except ValueError:
        return False


if __name__ == "__main__":
    main()
